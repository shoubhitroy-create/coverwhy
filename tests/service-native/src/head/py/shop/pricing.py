"""Order pricing; exists only to be measured."""

RATES = {"std": 20, "low": 5}


def tax(amount, kind="std"):
    if kind not in RATES:
        raise KeyError(kind)
    return amount * RATES[kind] // 100


def shipping(weight, express=False):
    cost = 5
    if (weight > 10
            and not express):
        cost += 3
    elif weight < 0:
        raise ValueError(weight)
    if express:
        cost *= 2
    return cost


def discount(amount, code):
    if code == "HALF":
        return amount // 2
    if code == "FREE":
        return 0
    return amount


def refund(amount, days):
    if days > 30:
        late = True
        amount = 0
        return amount if late else None
    amount -= 1
    return amount
