"""Exception ของ business logic — route แปลงเป็นข้อความแจ้งผู้ใช้"""


class ServiceError(Exception):
    """ข้อผิดพลาดที่แสดงให้ผู้ใช้เห็นได้ (ข้อความเป็นภาษาไทย)"""

    def __init__(self, message: str, field: str | None = None):
        super().__init__(message)
        self.message = message
        self.field = field


class ValidationError(ServiceError):
    pass


class DuplicateError(ServiceError):
    pass


class PermissionDenied(ServiceError):
    pass


class NotFound(ServiceError):
    pass
