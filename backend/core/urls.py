from django.urls import path
from . import views

urlpatterns = [
    path('health/', views.health),
    path('players/session/', views.create_session),
    path('rooms/', views.rooms),
    path('rooms/<str:key>/', views.room_detail),
    path('rooms/<str:key>/join/', views.join_room),
    path('rooms/<str:key>/start/', views.start_game),
    path('rooms/<str:key>/leave/', views.leave_room),
    path('rooms/<str:key>/rematch/', views.rematch),
    path('rooms/<str:key>/select/', views.select_number),
    path('rooms/<str:key>/announce/', views.announce_number),
]
