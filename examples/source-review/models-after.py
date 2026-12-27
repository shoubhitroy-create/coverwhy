class Payload(TypedDict, total=False):
    value: int
class Position(NamedTuple):
    y: int
    x: int
class Node:
    __slots__ = ("x", "z")
    __match_args__ = ("z", "x")
