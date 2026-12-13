"""รวม import model ทุกตัว เพื่อให้ Alembic autogenerate และ relationship แบบ string หาเจอ"""
from app.modules.audit.models import AuditLog
from app.modules.auth.models import LoginLog
from app.modules.rbac.models import Permission, Role, RolePermission
from app.modules.settings.models import SystemSetting
from app.modules.users.models import User

__all__ = ["AuditLog", "LoginLog", "Permission", "Role", "RolePermission", "SystemSetting", "User"]
