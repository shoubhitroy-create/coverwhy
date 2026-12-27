def retrieve():
    logger.warning("Start")
    return requests.get("private-placeholder", timeout=5)
def emit():
    return open("placeholder", "r", encoding="utf-8")
