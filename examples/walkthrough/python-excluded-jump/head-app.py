def parse_port(raw):
    value = int(raw)
    if value <= 0 or value > 65535:  # pragma: no cover
        raise ValueError("port out of range")
    return value


def format_endpoint(host, raw_port):
    port = parse_port(raw_port)
    return f"{host}:{port}"


def debug_banner(host, port):  # pragma: no cover
    label = f"{host}:{port}"
    return f"[debug] listening on {label}"
