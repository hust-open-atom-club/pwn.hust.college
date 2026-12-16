from urllib.parse import urlencode, urljoin
from urllib.request import urlopen, Request
from urllib.error import URLError
import re

from CTFd.models import  Users, db
from CTFd.utils import user as current_user
from CTFd.utils.helpers import error_for, get_errors, markup
from CTFd.utils.logging import log
from CTFd.plugins.dojo_plugin.models import UserProfiles
from ...account_security import legacy_sso_to_oauth_id


from xml.etree import ElementTree

class Settings:
    def __init__(self):
        self.DEBUG = True
        self.CAS_SERVER_URL = 'https://pass.hust.edu.cn/cas/login'
        self.CAS_ADMIN_PREFIX = None
        self.CAS_EXTRA_LOGIN_PARAMS = None
        self.CAS_IGNORE_REFERER = False
        self.CAS_LOGOUT_COMPLETELY = True
        self.CAS_REDIRECT_URL = 'https://pwn.cse.hust.edu.cn/cas-login/'
        self.CAS_RETRY_LOGIN = False
        self.CAS_VERSION = '2'

    def __getattr__(self, item):
        raise AttributeError(f'Setting {item} not found')

settings = Settings()



def _verify_cas2(ticket, service):
    """Verifies CAS 2.0+ XML-based authentication ticket."""
    headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/58.0.3029.110 Safari/537.3'}
    params = {'ticket': ticket, 'service': service}
    url = urljoin(settings.CAS_SERVER_URL, 'proxyValidate') + '?' + urlencode(params)
    request = Request(url, headers=headers)

    try:
        with urlopen(request,timeout=2) as page:
            response = page.read()
            tree = ElementTree.fromstring(response)
            if tree[0].tag.endswith('authenticationSuccess'):
                return tree[0][0].text
            else:
                return None
    except URLError as e:
        print(f"URL Error: {e.reason}")
        return None


def _sso_to_oauth_id(student_id):
    """CAS studentID -> oauth_id：带字母前缀（U/M/D...）去前缀，纯数字全量保留；非法返回 None。"""
    m = re.fullmatch(r"(?i)([a-z])?(\d+)", student_id.strip())
    return int(m.group(2)) if m else None


def register_sso(studentID):
    errors = get_errors()
    name = studentID.strip()
    email_address = studentID.strip().lower()+"@hust.edu.cn"
    bracket_id = None
    oauth_id = _sso_to_oauth_id(studentID)
    # website = request.form.get("website")
    # affiliation = request.form.get("affiliation")
    # country = request.form.get("country")
    # registration_code = str(request.form.get("registration_code", ""))
    # bracket_id = request.form.get("bracket_id", None)

    names = (
        Users.query.add_columns(Users.name, Users.id).filter_by(name=name).first()
    )
    emails = (
        Users.query.add_columns(Users.email, Users.id)
        .filter_by(email=email_address)
        .first()
    )
    if names:
        errors.append("That user name is already taken")
    if emails:
        errors.append("That email has already been used")

    if errors or oauth_id is None:
        return None

    # 学号可能仍被其他账号的 profile 行占用（如普通注册时用学号当用户名、之后改名），
    # 插入会撞 original_stu_id 唯一约束，须在建号前拒绝而不是在事务里炸 500
    if UserProfiles.query.filter_by(original_stu_id=name).first():
        errors.append("That student id has already been used")
        return None

    # SSO accounts authenticate through CAS only: omit the password so it stays
    # NULL and CTFd rejects local password logins for this account.
    user = Users(
        name=name,
        email=email_address,
        oauth_id=oauth_id,
        verified=True,
    )
    db.session.add(user)
    db.session.commit()

    log(
        "registrations",
        format="[{date}] {ip} - {name} registered with {email}",
        name=user.name,
        email=user.email,
    )
    db.session.close()
    return user



class CASBackend(object):
    """CAS authentication backend"""

    def authenticate(self,ticket):
        service = settings.CAS_REDIRECT_URL
        username = _verify_cas2(ticket, service)
        if username is None:
            return None
        oauth_id = _sso_to_oauth_id(username)
        # 必须在查询前拒绝非法格式：filter_by(oauth_id=None) 会生成 IS NULL 条件，
        # 误匹配到任意普通注册账号（oauth_id 为空者），导致认证绕过
        if oauth_id is None:
            return None
        user = Users.query.filter_by(oauth_id=oauth_id).first()

        if user:
            return user
        # 绑定分支：同 email 既有账号（普通注册/管理员建号/历史截断）-> 补绑 oauth_id 并置 SSO 标志
        existing = Users.query.filter_by(
            email=username.strip().lower() + "@hust.edu.cn"
        ).first()
        if existing:
            if existing.oauth_id is not None and existing.oauth_id != oauth_id:
                # Old code parsed plain-digit ids as int(student_id[1:]); let
                # CAS repair such a row instead of locking the student out.
                if existing.oauth_id != legacy_sso_to_oauth_id(username):
                    return None
            existing.oauth_id = oauth_id
            # A locally set password must not keep working after binding to CAS.
            # Leave it NULL (like register_sso) so no undisclosed password
            # blocks password/email confirmation in settings. Use a bulk update
            # because assigning None through the ORM triggers Users.validate_password
            # and hashes the string "None".
            db.session.flush()
            db.session.execute(
                Users.__table__.update()
                .where(Users.id == existing.id)
                .values(password=None)
            )
            profile = UserProfiles.query.filter_by(user_id=existing.id).first()
            student_id = username.strip()
            if profile is None:
                conflict = UserProfiles.query.filter_by(
                    original_stu_id=student_id
                ).first()
                if conflict is None:
                    db.session.add(
                        UserProfiles(
                            user_id=existing.id,
                            original_stu_id=student_id,
                            is_sso=True,
                        )
                    )
            else:
                profile.is_sso = True
                conflict = UserProfiles.query.filter(
                    UserProfiles.user_id != existing.id,
                    UserProfiles.original_stu_id == student_id,
                ).first()
                if conflict is None:
                    profile.original_stu_id = student_id
            db.session.commit()
            return existing
        # user will have an "unusable" password
        user = register_sso(username)
        return user

    def get_user(self, user_id):
        """Retrieve the user's entry in the User model if it exists"""

    def get_login_url():
        """Generates CAS login URL"""
        params = {'service': settings.CAS_REDIRECT_URL}
        #return urlopen(settings.CAS_SERVER_URL)
        return urljoin(settings.CAS_SERVER_URL, 'login') + '?' + urlencode(params)
