"""Guards that reserve SSO identifiers for university accounts."""
import re

SSO_EMAIL_DOMAIN = "hust.edu.cn"
STUDENT_ID_PATTERN = re.compile(r"^[A-Za-z]?\d{8,}$")


def is_sso_email(email):
    """True for addresses in the domain reserved for CAS-provisioned accounts."""
    email = (email or "").strip().lower()
    if email.count("@") != 1:
        return False
    domain = email.rsplit("@", 1)[1].rstrip(".")
    return domain == SSO_EMAIL_DOMAIN


def looks_like_student_id(name):
    """True for names that look like a HUST student ID (e.g. U202412345)."""
    return isinstance(name, str) and bool(STUDENT_ID_PATTERN.fullmatch(name.strip()))


def legacy_sso_to_oauth_id(student_id):
    """Old parser: int(student_id[1:]). Only for repairing legacy rows."""
    digits = (student_id or "").strip()[1:]
    return int(digits) if digits.isdigit() else None
