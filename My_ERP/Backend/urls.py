"""
URL configuration for Backend project.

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
from django.contrib import admin
from django.urls import path, include

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/users/', include('apps.Users.urls')),
    path('api/finance/', include('apps.Finance.urls')),
    path('api/payroll/', include('apps.Payroll.urls')),
    path('api/assets/', include('apps.Assets.urls')),
    path('api/ap/', include('apps.AP.urls')),
    path('api/ar/', include('apps.AR.urls')),
    path('api/inventory/', include('apps.Inventory.urls')),
    path('api/orders/', include('apps.Orders.urls')),
    path('api/purchase/', include('apps.Purchase.urls')),
    path('api/reporting/', include('apps.Reporting.urls')),
    path('api/billing/', include('apps.Billing.urls')),
    path('api/contact/', include('apps.Contact.urls')),
]
