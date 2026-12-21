"""Display labels only. Never change the account name used for authentication."""
import re

from flask import json, request
from CTFd.utils import get_config
from CTFd.utils.user import is_admin

from .models import UserProfiles


def profiles_for(ids):
    ids = set(ids)
    if not ids:
        return {}
    profiles = UserProfiles.query.filter(UserProfiles.user_id.in_(ids)).all()
    return {p.user_id: p for p in profiles}


def contains_student_id(value, profile):
    if not (value and profile and profile.is_sso and profile.original_stu_id):
        return False
    value = value.casefold()
    student_id = profile.original_stu_id.casefold()
    if student_id in value:
        return True
    # Legacy/admin-created accounts can still use the prefixless student id as
    # their name after CAS binding normalizes the profile to the prefixed form.
    numeric = re.fullmatch(r"[a-z]?(\d{8,})", student_id)
    return bool(numeric and numeric.group(1) in value)


def public_name(user_id, name, profile):
    # For non-SSO accounts original_stu_id stores a registration name.
    if profile is None or contains_student_id(name, profile):
        return f"Hacker-{user_id}"
    return name


def public_label(user):
    return public_name(user.id, user.name, profiles_for([user.id]).get(user.id))


def notification_label(user):
    """QQ solve broadcast label: Hacker + last four digits of the student ID.

    Non-SSO accounts have no student ID, so they keep the last four characters
    of their account name. Full student IDs are never placed in broadcasts.
    """
    profile = profiles_for([user.id]).get(user.id)
    student_id = profile.original_stu_id if profile and profile.is_sso else None
    if student_id:
        digits = re.sub(r"\D", "", student_id)
        suffix = (digits or student_id)[-4:]
    else:
        suffix = (user.name or "").strip()[-4:] or str(user.id)[-4:]
    return f"Hacker {suffix}"


def page_labels(users):
    """Only use on private, uncached responses, never in shared rankings."""
    users = list(users)
    profiles = profiles_for(u.id for u in users)
    admin = is_admin()
    labels = {}
    for user in users:
        profile = profiles.get(user.id)
        label = public_name(user.id, user.name, profile)
        if admin and profile and profile.is_sso:
            label = f"{label} ({profile.original_stu_id})"
        labels[user.id] = label
    return labels


def account_rows(path, data, team_mode):
    """Yield user records with the ID key used by each CTFd 3.6 response."""
    if re.fullmatch(r"/api/v1/users(?:/me|/[0-9]+)?", path):
        for row in data if isinstance(data, list) else [data]:
            yield row, "id"
    elif re.fullmatch(r"/api/v1/users/(?:me|[0-9]+)/(?:solves|fails)", path):
        for row in data:
            if row.get("user"):
                yield row["user"], "id"
    elif path == "/api/v1/scoreboard" and team_mode:
        for team in data:
            for row in team.get("members", []):
                yield row, "id"
    elif not team_mode:
        if path.startswith("/api/v1/scoreboard/top/"):
            for row in data.values():
                yield row, "id"
        elif path == "/api/v1/scoreboard" or re.fullmatch(r"/api/v1/challenges/[^/]+/solves", path):
            for row in data:
                yield row, "account_id"


def protect_account_responses(response):
    # Apply after CTFd's own response cache, without modifying cached objects.
    path = request.path.rstrip("/")
    if (path in ("/hacker", "/settings") or path.startswith("/hacker/")
            or (path.startswith("/dojo/") and "/admin" in path)):
        response.cache_control.private = True
        response.cache_control.no_store = True
    if not (response.status_code == 200 and response.is_json
            and (path.startswith(("/api/v1/users", "/api/v1/scoreboard"))
                 or re.fullmatch(r"/api/v1/challenges/[^/]+/solves", path))):
        return response
    payload = response.get_json()
    if not isinstance(payload, dict) or not payload.get("data"):
        return response
    rows = list(account_rows(path, payload["data"], get_config("user_mode") == "teams"))
    if not rows:
        return response
    response.cache_control.private = True
    response.cache_control.no_store = True
    if is_admin():
        return response
    profiles = profiles_for(row[key] for row, key in rows)
    for row, key in rows:
        user_id = row[key]
        profile = profiles.get(user_id)
        row["name"] = public_name(user_id, row["name"], profile)
        if "oauth_id" in row:
            row["oauth_id"] = None
        if "email" in row and (profile is None or contains_student_id(row["email"], profile)):
            row["email"] = None
    response.set_data(json.dumps(payload))
    return response
