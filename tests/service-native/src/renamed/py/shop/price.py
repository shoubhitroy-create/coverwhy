"""Order pricing; exists only to be measured."""

RATES = {"std": 20, "low": 5}


def tax(amount, kind="std"):
    if kind not in RATES:
        raise KeyError(kind)
    return amount * RATES[kind] // 100


def shipping(weight, express=False):
    cost = 5
    if weight > 10:
        cost += 3
    if express:
        cost *= 2
    return cost


def refund(amount, days):
    if days > 60:
        late = True
        amount = 0
        return amount if late else None
    amount -= 1
    return amount
