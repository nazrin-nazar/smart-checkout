from django.urls import path
from . import views
from django.contrib.auth import views as auth_views

urlpatterns = [
    path('checkout/', views.checkout_page, name='checkout_page'),
    path('api/product/<int:product_id>/', views.get_product, name='get_product'),
    path('api/complete_order/', views.complete_order, name='complete_order'),
    path('receipt/<int:order_id>/', views.receipt_page, name='receipt_page'),
    path('login/',auth_views.LoginView.as_view(template_name='products/login.html'), name='login'),
    path('logout/',auth_views.LogoutView.as_view(), name='logout'),
    path('manage/',views.manage_products, name='manage_products'),
    path('manage/add/', views.product_add, name='product_add'),
    path('manage/<int:pk>/edit/', views.product_edit, name='product_edit'),
    path('manage/<int:pk>/toggle/', views.product_toggle, name='product_toggle'),
    path('manage/report/', views.sales_report, name='sales_report'),
    path('home/', views.home_redirect, name='home'),
    path('cashier/', views.cashier_page, name='cashier_page'),
    path('cashier/<int:pk>/', views.verify_order, name='verify_order'),
    path('pay/<int:pk>/', views.pay_online, name='pay_online'),
    path('recommend/<int:product_id>/', views.recommendations, name='recommendations'),
    path('enter/', views.customer_entry, name='customer_entry'),
    path('manage/orders/', views.order_list, name='order_list'),
    path('api/search/', views.search_products, name='search_products'),
]
