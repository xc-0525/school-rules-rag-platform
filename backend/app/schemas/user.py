"""用户账号管理的 API 模型（仅管理员可用）。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class UserItem(BaseModel):
    """用户列表项。绝不包含 password。"""

    id: int
    username: str
    nickname: str = ""
    role: str = "student"
    # 业务域（仅 staff 生效）：repair,ticket,reservation,lostfound,notice,knowledge
    staff_scope: str = ""
    status: int = 1
    # N-20 身份画像（管理员可补录）
    education_level: str = "unset"
    college: str | None = None
    grade: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class UserPage(BaseModel):
    """用户列表分页结果。

    has_more 由 offset + 本页条数 < total 判定，总数恰好整页时不会多请求一次空页。
    """

    items: list[UserItem] = Field(default_factory=list)
    total: int = 0
    limit: int = 20
    offset: int = 0
    has_more: bool = False


class UserUpdateRequest(BaseModel):
    """修改用户资料。字段为 None 表示不改；用户名不可改（是登录标识）。"""

    nickname: str | None = None
    role: str | None = None
    # 仅 staff 可分配；传空串且角色为 staff 时后端拒绝（至少一个业务域）
    staff_scope: str | None = None
    status: int | None = None
    # N-20：管理员补录身份
    education_level: str | None = None
    college: str | None = None
    grade: str | None = None


class UserCreateRequest(BaseModel):
    """管理员新建账号：可直接创建业务处理人并一次性分配业务域。"""

    username: str = ""
    password: str = ""
    nickname: str = ""
    role: str = "student"
    staff_scope: str = ""
    education_level: str | None = None
    college: str | None = None
    grade: str | None = None


class ResetPasswordRequest(BaseModel):
    """重置密码（管理员代改，无需旧密码）。"""

    new_password: str = ""
