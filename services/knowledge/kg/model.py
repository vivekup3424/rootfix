"""Plain data shared by the extractors, the loaders and the retrievers."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Symbol:
    id: str            # "orders/clients.py::reserve"
    file: str          # repo-relative path
    name: str          # qualified within the file: "Store.Lookup", "routes.func3"
    kind: str          # function | method | closure | class | type | var | const
    start: int         # first line (doc comment included for Go)
    end: int
    parent: str = ""   # enclosing symbol id (closures, methods, nested functions)


@dataclass(frozen=True)
class Ref:
    src: str
    dst: str
    kind: str          # calls | uses


@dataclass(frozen=True)
class Route:
    """An HTTP endpoint served by handler."""
    handler: str
    service: str
    method: str
    path: str


@dataclass(frozen=True)
class ClientCall:
    """An HTTP call from src to another service's endpoint."""
    src: str
    service: str
    method: str
    path: str


@dataclass
class Code:
    """What the extractors know about one checkout."""
    symbols: list[Symbol] = field(default_factory=list)
    refs: list[Ref] = field(default_factory=list)
    routes: list[Route] = field(default_factory=list)
    client_calls: list[ClientCall] = field(default_factory=list)

    def extend(self, other: "Code") -> None:
        self.symbols += other.symbols
        self.refs += other.refs
        self.routes += other.routes
        self.client_calls += other.client_calls

    def by_file(self) -> dict[str, list[Symbol]]:
        out: dict[str, list[Symbol]] = {}
        for s in self.symbols:
            out.setdefault(s.file, []).append(s)
        return out


def service_of(path: str) -> str:
    """Convention: a service is a top-level directory of the repo."""
    return path.split("/", 1)[0] if "/" in path else ""


def endpoint_id(service: str, method: str, path: str) -> str:
    return f"{service} {method.upper()} {path}"


def innermost(symbols: list[Symbol], line: int) -> Symbol | None:
    """The smallest symbol of one file that contains line."""
    hits = [s for s in symbols if s.start <= line <= s.end]
    return min(hits, key=lambda s: (s.end - s.start, -s.start)) if hits else None
