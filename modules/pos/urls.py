from django.urls import path

from . import terminal_views


urlpatterns = [
    path("app/pos-terminal/", terminal_views.terminal, name="pos_terminal"),
    path("app/pos-terminal/state/", terminal_views.terminal_state, name="pos_terminal_state"),
    path("app/pos-terminal/realtime/", terminal_views.terminal_realtime_changes, name="pos_terminal_realtime_changes"),
    path("app/pos-terminal/orders/", terminal_views.terminal_order_create, name="pos_terminal_order_create"),
    path("app/pos-terminal/customers/", terminal_views.terminal_customers, name="pos_terminal_customers"),
    path("app/pos-terminal/products/<int:product_id>/options/", terminal_views.terminal_product_options, name="pos_terminal_product_options"),
    path("app/pos-terminal/orders/<int:order_id>/", terminal_views.terminal_order_detail, name="pos_terminal_order_detail"),
    path("app/pos-terminal/orders/<int:order_id>/cancel/", terminal_views.terminal_order_cancel, name="pos_terminal_order_cancel"),
    path("app/pos-terminal/orders/<int:order_id>/refund/", terminal_views.terminal_order_refund, name="pos_terminal_order_refund"),
    path("app/pos-terminal/orders/<int:order_id>/return/", terminal_views.terminal_order_return, name="pos_terminal_order_return"),
    path("app/pos-terminal/orders/<int:order_id>/stock-demand/", terminal_views.terminal_order_stock_demand, name="pos_terminal_order_stock_demand"),
    path("app/pos-terminal/orders/<int:order_id>/receipt/", terminal_views.terminal_order_receipt, name="pos_terminal_order_receipt"),
    path("app/pos-terminal/orders/<int:order_id>/pay/", terminal_views.terminal_order_pay, name="pos_terminal_order_pay"),
    path("app/pos-terminal/orders/<int:order_id>/loyalty/", terminal_views.terminal_order_loyalty, name="pos_terminal_order_loyalty"),
    path("app/pos-terminal/loyalty/enroll/", terminal_views.terminal_loyalty_enroll, name="pos_terminal_loyalty_enroll"),
    path("app/pos-terminal/loyalty/<int:wallet_id>/expire/", terminal_views.terminal_loyalty_expire, name="pos_terminal_loyalty_expire"),
    path("app/pos-terminal/orders/<int:order_id>/split/", terminal_views.terminal_order_split, name="pos_terminal_order_split"),
    path("app/pos-terminal/orders/<int:order_id>/merge/", terminal_views.terminal_order_merge, name="pos_terminal_order_merge"),
    path("app/pos-terminal/orders/<int:order_id>/employee-meal/", terminal_views.terminal_employee_meal, name="pos_terminal_employee_meal"),
    path("app/pos-terminal/sessions/<int:session_id>/close/", terminal_views.terminal_session_close, name="pos_terminal_session_close"),
    path("app/pos-terminal/internal-usage/", terminal_views.terminal_internal_usage, name="pos_terminal_internal_usage"),
    path("app/pos-terminal/stock-demands/<int:demand_id>/outlet-order/", terminal_views.terminal_outlet_order_from_demand, name="pos_terminal_outlet_order_from_demand"),
    path("app/pos-terminal/outlet-orders/<int:outlet_order_id>/", terminal_views.terminal_outlet_order_action, name="pos_terminal_outlet_order_action"),
    path("app/pos-terminal/hardware/", terminal_views.terminal_hardware_event, name="pos_terminal_hardware_event"),
    path("app/pos-terminal/hardware/command/", terminal_views.terminal_hardware_command, name="pos_terminal_hardware_command"),
    path("app/pos-terminal/omnichannel/sync/", terminal_views.terminal_omnichannel_sync, name="pos_terminal_omnichannel_sync"),
    path("integrations/omnichannel/<str:provider>/<int:profile_id>/webhook/", terminal_views.terminal_omnichannel_webhook, name="pos_terminal_omnichannel_webhook"),
    path("app/pos-terminal/tables/<int:table_id>/layout/", terminal_views.terminal_table_layout, name="pos_terminal_table_layout"),
    path("app/pos-terminal/kitchen/<int:ticket_id>/", terminal_views.terminal_kitchen_action, name="pos_terminal_kitchen_action"),
]
