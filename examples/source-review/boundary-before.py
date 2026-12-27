def retrieve():
    logger.info("Start")
    return requests.get("private-placeholder")
def emit():
    return open("placeholder", "r")
