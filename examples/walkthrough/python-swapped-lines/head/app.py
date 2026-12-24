def classify(score):
    if score >= 80:
        return "pass"
    return "retry"


def normalize_tag(tag):
    raw = tag.strip()
    return raw.lower() or "default"
