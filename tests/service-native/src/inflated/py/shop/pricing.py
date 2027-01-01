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


def labels():
    names = []
    names.append("label-01")
    names.append("label-02")
    names.append("label-03")
    names.append("label-04")
    names.append("label-05")
    names.append("label-06")
    names.append("label-07")
    names.append("label-08")
    names.append("label-09")
    names.append("label-10")
    names.append("label-11")
    names.append("label-12")
    names.append("label-13")
    names.append("label-14")
    names.append("label-15")
    names.append("label-16")
    names.append("label-17")
    names.append("label-18")
    names.append("label-19")
    names.append("label-20")
    names.append("label-21")
    names.append("label-22")
    names.append("label-23")
    names.append("label-24")
    names.append("label-25")
    names.append("label-26")
    names.append("label-27")
    names.append("label-28")
    names.append("label-29")
    names.append("label-30")
    names.append("label-31")
    names.append("label-32")
    names.append("label-33")
    names.append("label-34")
    names.append("label-35")
    names.append("label-36")
    names.append("label-37")
    names.append("label-38")
    names.append("label-39")
    names.append("label-40")
    names.append("label-41")
    names.append("label-42")
    names.append("label-43")
    names.append("label-44")
    names.append("label-45")
    names.append("label-46")
    names.append("label-47")
    names.append("label-48")
    names.append("label-49")
    names.append("label-50")
    names.append("label-51")
    names.append("label-52")
    names.append("label-53")
    names.append("label-54")
    names.append("label-55")
    names.append("label-56")
    names.append("label-57")
    names.append("label-58")
    names.append("label-59")
    names.append("label-60")
    return names


def refund(amount, days):
    if days > 30:
        late = True
        amount = 0
        return amount if late else None
    amount -= 1
    return amount
