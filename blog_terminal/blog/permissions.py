"""
接口权限公共工具。

独立成模块的原因：早期 _require_superuser 定义在 views.py，媒体视图
（music / art / uploads）反向 import views；一旦 views 顶部再 import 这些
媒体模块就会形成循环导入（views → assets → music → views）。集中到这里后，
所有视图模块只依赖本模块，不再互相依赖。
"""
from rest_framework import status
from rest_framework.response import Response


def require_superuser(request, detail: str = "仅博主可操作") -> Response | None:
    """博主（超级管理员）权限校验；无权限时返回 403 响应"""
    if not request.user.is_superuser:
        return Response({"detail": detail}, status=status.HTTP_403_FORBIDDEN)
    return None
