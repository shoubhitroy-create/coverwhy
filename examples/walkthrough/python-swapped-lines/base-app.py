def classify(score):
    if score >= 80:
        return "pass"
    return "retry"


def normalize_tag(tag):
    cleaned = tag.strip().lower()
    return cleaned or "default"
