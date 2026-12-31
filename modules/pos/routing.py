from django.urls import path

from .consumers import POSRealtimeConsumer


websocket_urlpatterns = [
    path("ws/pos/<int:session_id>/", POSRealtimeConsumer.as_asgi()),
]
