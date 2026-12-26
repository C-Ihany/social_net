from django.urls import path
from . import views

app_name = 'legal'

urlpatterns = [
    path('cgu/', views.cgu_view, name='cgu'),
    path('confidentialite/', views.confidentialite_view, name='confidentialite'),
    path('<slug:doc>/pdf/', views.pdf_view, name='pdf'),
    path('securite-enfants/', views.securite_enfants_view, name='securite-enfants'),
    path('child-safety/', views.securite_enfants_view),
]
