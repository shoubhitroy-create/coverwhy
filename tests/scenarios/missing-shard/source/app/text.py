def greet(name):
    if not name:
        return "hi"
    return f"hi {name}"


def shout(name):
    return greet(name).upper()
