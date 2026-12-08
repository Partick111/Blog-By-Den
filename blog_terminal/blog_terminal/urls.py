"""
URL configuration for blog_terminal project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    # 业务接口统一挂载在 /api/ 下（前端 Vite dev 代理同路径转发）
    path("api/", include("blog.urls")),
]

if settings.DEBUG:
    # 开发期由 Django 直接提供媒体文件（音乐等）；生产由 Nginx alias 提供
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
