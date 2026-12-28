"""Optional regeneration of the synthetic examples using FastAPI and Pydantic.

No server is started and the routes are never executed. The core analyzer
does not depend on either package.
"""
from pathlib import Path
from typing import Literal
import json

from fastapi import FastAPI
from pydantic import BaseModel


class OldInput(BaseModel):
    name: str
    mode: Literal["a", "b"]


class NewInput(BaseModel):
    name: str
    mode: Literal["a"]
    count: int


class OldOutput(BaseModel):
    status: Literal["ok"]
    score: int


class NewOutput(BaseModel):
    status: Literal["ok", "pending"]
    score: float


def main():
    base, head = FastAPI(), FastAPI()

    @base.post("/items", response_model=OldOutput)
    def old(body: OldInput):
        raise RuntimeError("schema example only")

    @head.post("/items", response_model=NewOutput)
    def new(body: NewInput):
        raise RuntimeError("schema example only")

    @base.get("/old")
    def former():
        raise RuntimeError("schema example only")

    directory = Path(__file__).resolve().parent
    for name, app in (("base.json", base), ("candidate.json", head)):
        (directory / name).write_text(json.dumps(app.openapi(), indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
