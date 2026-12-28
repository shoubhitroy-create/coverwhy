class Payload(TypedDict):
    value: int
class Position(NamedTuple):
    x: int
    y: int
class Node:
    __slots__ = ("x", "y")
    __match_args__ = ("x", "y")
