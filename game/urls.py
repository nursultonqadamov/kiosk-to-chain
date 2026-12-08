from django.urls import path

from . import views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("day/next/", views.next_day, name="next_day"),
    path("day/simulate/", views.simulate, name="simulate"),
    path("sale/", views.manual_sale, name="manual_sale"),
    path("withdraw/", views.withdraw, name="withdraw"),
    path("stage/upgrade/", views.upgrade_stage, name="upgrade_stage"),
    path("store/select/", views.select_store, name="select_store"),
    path("game/new/", views.new_game, name="new_game"),

    path("inventory/", views.inventory, name="inventory"),
    path("inventory/price/", views.set_price, name="set_price"),

    path("orders/", views.orders_page, name="orders"),
    path("orders/new/", views.order_create, name="order_create"),
    path("orders/<int:order_id>/cancel/", views.order_cancel, name="order_cancel"),

    path("ledger/", views.ledger, name="ledger"),
    path("reports/", views.reports_page, name="reports"),

    path("automation/", views.automation_page, name="automation"),
    path("automation/new/", views.rule_create, name="rule_create"),
    path("automation/<int:rule_id>/toggle/", views.rule_toggle, name="rule_toggle"),
    path("automation/<int:rule_id>/delete/", views.rule_delete, name="rule_delete"),

    path("adaptation/", views.adaptation_page, name="adaptation"),
    path("adaptation/settings/", views.adaptation_settings, name="adaptation_settings"),
    path("adaptation/reset/", views.adaptation_reset, name="adaptation_reset"),

    path("network/", views.network, name="network"),
    path("network/open/", views.store_open, name="store_open"),
]
