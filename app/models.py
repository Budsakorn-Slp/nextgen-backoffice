"""รวม import model ทุกตัว เพื่อให้ Alembic autogenerate และ relationship แบบ string หาเจอ"""
from app.core.sequences import DocumentSequence
from app.modules.audit.models import AuditLog
from app.modules.auth.models import LoginLog
from app.modules.customers.models import Customer
from app.modules.devices.models import Device, DeviceIdentifier
from app.modules.master_data.models import Brand, DeviceModel, FaultType, ModelFaultPrice, RepairShop, RepairStatus
from app.modules.repairs.models import Repair, RepairAttachment, RepairItem, RepairNote, RepairStatusHistory
from app.modules.rbac.models import Permission, Role, RolePermission
from app.modules.settings.models import SystemSetting
from app.modules.users.models import User
from app.modules.wages.models import CloserWage, RepairWage

__all__ = ["FaultType", "ModelFaultPrice", "RepairShop", "RepairStatus", "Repair", "RepairAttachment", "RepairItem", "RepairNote", "RepairStatusHistory", "Brand", "Customer", "Device", "DeviceIdentifier", "DeviceModel", "DocumentSequence", "AuditLog", "LoginLog", "Permission", "Role", "RolePermission", "SystemSetting", "User", "CloserWage", "RepairWage"]
