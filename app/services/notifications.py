from app.extensions import db
from app.models import Notification, User


def users_with_permission(company_id, permission):
    users = User.query.filter(User.is_active_flag.is_(True),
                              (User.company_id == company_id) | (User.company_id.is_(None))).all()
    return [u for u in users if u.can(permission) and (u.company_id == company_id or u.is_superadmin)]


def notify(users, company_id, title, message=None, link=None, level="info", exclude_id=None):
    seen = set()
    for u in users:
        if u.id in seen or u.id == exclude_id:
            continue
        seen.add(u.id)
        db.session.add(Notification(user_id=u.id, company_id=company_id, title=title[:150],
                                    message=(message or "")[:500] or None, link=link, level=level))
