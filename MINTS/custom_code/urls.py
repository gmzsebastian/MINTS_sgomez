from django.urls import path

from .views import QuickAddTargetView, FieldCutoutView, TriggerPanelPartialView

app_name = 'custom_code'

urlpatterns = [
    path('add/', QuickAddTargetView.as_view(), name='quick-add-target'),
    path('cutout/<int:pk>/', FieldCutoutView.as_view(), name='field-cutout'),
    path('<int:pk>/trigger-panel/', TriggerPanelPartialView.as_view(), name='trigger-panel'),
]
