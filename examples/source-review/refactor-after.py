def later():
    """Construct the result."""
    x = 1
    y = x + 2
    return y
def process():
    with open("data") as fd:
        return fd.read()

class Store:
    defaults = []
