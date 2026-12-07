"""Python 3.10+ KWIC CLI, composed through synchronous event notifications."""

from __future__ import annotations

import argparse
from collections import defaultdict
from collections.abc import Callable, Iterable
import io
from pathlib import Path
import socket
import sys
from typing import Any


class EventBus:
    """Deliver events to subscribers in registration order, on the same thread."""

    def __init__(self) -> None:
        self._handlers: dict[str, list[Callable[..., None]]] = defaultdict(list)

    def subscribe(self, event: str, handler: Callable[..., None]) -> None:
        self._handlers[event].append(handler)

    def publish(self, event: str, *args: Any) -> None:
        for handler in tuple(self._handlers[event]):
            handler(*args)


class LineNormalizer:
    def __init__(self, bus: EventBus) -> None:
        self.bus = bus
        bus.subscribe("raw_line", self.on_line)

    def on_line(self, line: str) -> None:
        words = line.split()  # Python's Unicode whitespace semantics.
        if words:
            self.bus.publish("words", words)


class CircularShifter:
    def __init__(self, bus: EventBus) -> None:
        self.bus = bus
        bus.subscribe("words", self.on_words)

    def on_words(self, words: list[str]) -> None:
        for start in range(len(words)):
            self.bus.publish("shift", " ".join(words[start:] + words[:start]))


class Alphabetizer:
    def __init__(self, bus: EventBus, reverse: bool = False) -> None:
        self.bus = bus
        self.reverse = reverse
        self.shifts: list[str] = []
        bus.subscribe("shift", self.shifts.append)
        bus.subscribe("input_complete", self.on_complete)

    def on_complete(self) -> None:
        # sorted is stable: ties retain line order, then starting-word order.
        self.bus.publish("sorted", sorted(self.shifts, key=str.casefold,
                                          reverse=self.reverse))


class FileOutput:
    def __init__(self, bus: EventBus, path: Path) -> None:
        self.path = path
        bus.subscribe("sorted", self.write)

    def write(self, lines: list[str]) -> None:
        with self.path.open("w", encoding="utf-8", newline="\n") as stream:
            for line in lines:
                stream.write(line + "\n")


def build_pipeline(output: Path, reverse: bool = False) -> EventBus:
    bus = EventBus()
    LineNormalizer(bus)
    CircularShifter(bus)
    Alphabetizer(bus, reverse=reverse)
    FileOutput(bus, output)
    return bus


def publish_input(bus: EventBus, lines: Iterable[str]) -> None:
    for line in lines:
        bus.publish("raw_line", line)
    bus.publish("input_complete")


def read_file(bus: EventBus, path: Path) -> None:
    with path.open("r", encoding="utf-8-sig", newline=None) as stream:
        publish_input(bus, stream)


def read_socket(bus: EventBus, host: str, port: int) -> None:
    # getaddrinfo also permits IPv6 bind addresses, e.g. ::1.
    address = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM,
                                 flags=socket.AI_PASSIVE)[0]
    family, kind, protocol, _, sockaddr = address
    with socket.socket(family, kind, protocol) as server:
        server.bind(sockaddr)
        server.listen(1)
        bound = server.getsockname()
        print(f"Listening on {bound[0]}:{bound[1]}", file=sys.stderr, flush=True)
        connection, _ = server.accept()
        with connection:
            # Incremental decoding handles BOM/code points split across packets.
            with connection.makefile("rb") as raw:
                with io.TextIOWrapper(raw, encoding="utf-8-sig", newline=None) as stream:
                    publish_input(bus, stream)


def port_number(value: str) -> int:
    try:
        port = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("port must be an integer") from exc
    if not 0 <= port <= 65535:
        raise argparse.ArgumentTypeError("port must be between 0 and 65535")
    return port


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stable Unicode KWIC index generator")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--input", type=Path, metavar="FILE", help="UTF-8 input file")
    source.add_argument("--listen", nargs=2, metavar=("HOST", "PORT"),
                        help="accept one TCP connection (EOF finishes input)")
    parser.add_argument("--output", required=True, type=Path, metavar="FILE")
    parser.add_argument("--reverse", action="store_true",
                        help="sort casefold keys descending, preserving tie order")
    args = parser.parse_args(argv)
    if args.listen:
        try:
            port = port_number(args.listen[1])
        except argparse.ArgumentTypeError as exc:
            parser.error(str(exc))
    bus = build_pipeline(args.output, reverse=args.reverse)
    try:
        if args.input is not None:
            read_file(bus, args.input)
        else:
            read_socket(bus, args.listen[0], port)
    except (OSError, UnicodeError) as exc:
        print(f"kwic: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("kwic: interrupted", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
