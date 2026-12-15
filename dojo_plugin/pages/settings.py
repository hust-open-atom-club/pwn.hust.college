from flask import url_for, render_template
from CTFd.models import UserTokens
from CTFd.utils import get_config
from CTFd.utils.helpers import get_infos, markup
from CTFd.utils.decorators import authed_only
from CTFd.utils.user import get_current_user, is_admin

from ..identity import contains_student_id, profiles_for
from ..models import SSHKeys, DiscordUsers
from ..utils.kook import get_kook_user
from ..qq_notify import user_qq_groups
from ..config import DISCORD_CLIENT_ID
from ..utils.discord import get_discord_member, discord_avatar_asset


@authed_only
def settings_override():
    infos = get_infos()

    user = get_current_user()
    tokens = UserTokens.query.filter_by(user_id=user.id).all()

    ssh_keys = SSHKeys.query.filter_by(user_id=user.id).all()

    kook_user = get_kook_user(user.id)
    qq_groups = user_qq_groups(user.id)

    discord_user = DiscordUsers.query.filter_by(user=user).first()
    discord_id = discord_user.discord_id if discord_user else None
    discord_member = get_discord_member(discord_id)

    prevent_name_change = get_config("prevent_name_change")

    if get_config("verify_emails") and not user.verified:
        confirm_url = markup(url_for("auth.confirm"))
        infos.append(
            markup(
                "Your email address isn't confirmed!<br>"
                "Please check your email to confirm your email address.<br><br>"
                f'To have the confirmation email resent please <a href="{confirm_url}">click here</a>.'
            )
        )

    profile = profiles_for([user.id]).get(user.id)
    mask_name = not is_admin() and (profile is None or contains_student_id(user.name, profile))
    mask_email = not is_admin() and (profile is None or contains_student_id(user.email, profile))
    return render_template(
        "settings.html",
        user=user,
        mask_name=mask_name,
        mask_email=mask_email,
        tokens=tokens,
        ssh_keys=[key.value for key in ssh_keys],
        prevent_name_change=prevent_name_change,
        infos=infos,
        kook_user=kook_user,
        qq_groups=qq_groups,
        discord_enabled=bool(DISCORD_CLIENT_ID),
        discord_user=discord_user,
        discord_member=discord_member,
        discord_avatar_asset=discord_avatar_asset,
    )
