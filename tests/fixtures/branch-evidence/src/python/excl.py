def f(a):
    if a:
        return 1
    else:  # pragma: no cover
        return 2


def g(a):
    if a:  # pragma: no branch
        a += 1
    return a


def h(x):
    try:
        x += 1
    finally:
        if x:
            x = 0
    with open(__file__) as fh:
        for _ in fh:
            break
    match x:
        case 0:
            return 0
        case _:
            return 1
