"""Version-one order, authentication and catalog routes."""

from django.urls import path

from api import accounts, catalog, orders

app_name = "api"

urlpatterns = [
    path("auth/login/", accounts.login, name="login"),
    path("auth/register/", accounts.register, name="register"),
    path("users/", accounts.users, name="users"),
    path("users/<uuid:user_id>/", accounts.user_detail, name="user-detail"),
    path("salons/", catalog.salons, name="salons"),
    path("salons/<uuid:salon_id>/", catalog.salon_detail, name="salon-detail"),
    path("salons/<uuid:salon_id>/catalog/", catalog.catalog, name="salon-catalog"),
    path("services/", catalog.services, name="services"),
    path("services/<uuid:service_id>/", catalog.service_detail, name="service-detail"),
    path("photos/upload/", orders.photo_upload, name="photo-upload"),
    path("photos/<uuid:photo_id>/", orders.photo_detail, name="photo-detail"),
    path("photos/<uuid:photo_id>/download/", orders.photo_download, name="photo-download"),
    path("orders/", orders.orders, name="orders"),
    path("orders/calculate-price/", orders.quote, name="order-quote"),
    path("orders/document-photo/quote/", orders.walk_in_quote, name="document-quote"),
    path("orders/document-photo/", orders.walk_in_order, name="document-order"),
    path("orders/document/", orders.walk_in_order),
    path("orders/<uuid:order_id>/", orders.order_detail, name="order-detail"),
    path("orders/<uuid:order_id>/status/", orders.change_status, name="order-status"),
    path("orders/<uuid:order_id>/reassign/", orders.reassign, name="order-reassign"),
    path("orders/<uuid:order_id>/pickup/", orders.complete_pickup),
    path("orders/<uuid:order_id>/complete-pickup/", orders.complete_pickup, name="order-pickup"),
    path("orders/<uuid:order_id>/pickup-reminder/", orders.pickup_reminder, name="pickup-reminder"),
    path(
        "orders/<uuid:order_id>/clarification-response/",
        orders.clarification, name="order-clarification",
    ),
]
