import datetime
import re


def container_created_at(container):
    # Docker uses RFC 3339 with up to nine fractional digits. Python 3.10
    # accepts only three or six digits; both views display whole seconds.
    stamp = re.sub(r"\.\d+", "", container.attrs["Created"])
    return datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
