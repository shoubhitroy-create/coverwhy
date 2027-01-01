def classify(n):
    if n < 0:
        return "neg"
    return "pos"


def both(a):
    if a:
        x = 1
    else:
        x = 2
    return x


def compound(a, b):
    if a and b:
        return 1
    return 0


def total(items):
    out = 0
    for item in items:
        out += item
    return out


def never(a):
    while a:
        a -= 1
    return a
