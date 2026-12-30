from django.urls import path

from ZOOT.ratelimit import ratelimit

from . import views, views_pro

app_name = 'sante'

urlpatterns = [
    # Public et patient
    path('',                                views.home,        name='home'),
    path('pro/<int:pk>/',                   views.pro_detail,  name='pro'),
    path('pro/<int:pk>/rendez-vous/',       ratelimit('15/h')(views.book), name='book'),
    path('pro/<int:pk>/justificatif/',      views.licence,     name='licence'),
    path('pro/<int:pk>/partager/',          ratelimit('20/h')(views.share_to_feed), name='share'),
    path('mes-rendez-vous/',                views.mes_rdv,     name='mes_rdv'),
    path('mes-rendez-vous/<int:pk>/annuler/', ratelimit('20/h')(views.rdv_cancel), name='rdv_cancel'),
    path('document/<int:pk>/',              ratelimit('120/m', methods=('GET',))(views.document), name='document'),

    path('ordonnance/<int:cid>/',           ratelimit('120/h', methods=('GET',))(views.ordonnance), name='ordonnance'),
    path('accepter/',                       views.accepter,    name='accepter'),
    path('<slug:doc>/pdf/',                 views.legal_pdf,   name='legal_pdf'),
    path('conditions/',                     views.legal_page,  {'doc': 'conditions'}, name='conditions'),
    path('confidentialite/',                views.legal_page,  {'doc': 'confidentialite'}, name='confidentialite'),

    # Espace du professionnel
    path('espace-pro/',                     views_pro.dashboard,    name='dashboard'),
    path('espace-pro/fiche/',               ratelimit('20/h')(views_pro.pro_register), name='pro_register'),
    path('espace-pro/agenda/',              views_pro.agenda,       name='agenda'),
    path('espace-pro/agenda/nouveau/',      views_pro.rdv_new,      name='rdv_new'),
    path('espace-pro/agenda/<int:pk>/',     views_pro.rdv_action,   name='rdv_action'),
    path('espace-pro/horaires/',            views_pro.horaires,     name='horaires'),
    path('espace-pro/conges/',              views_pro.conge_add,    name='conge_add'),
    path('espace-pro/conges/<int:pk>/supprimer/', views_pro.conge_delete, name='conge_delete'),
    path('espace-pro/patients/',            views_pro.patients,     name='patients'),
    path('espace-pro/patients/nouveau/',    views_pro.patient_form, name='patient_new'),
    path('espace-pro/patients/<int:pk>/',   views_pro.patient_detail, name='patient'),
    path('espace-pro/patients/<int:pk>/modifier/', views_pro.patient_form, name='patient_edit'),
    path('espace-pro/patients/<int:pk>/archiver/', views_pro.patient_archive, name='patient_archive'),
    path('espace-pro/patients/<int:pk>/supprimer/', views_pro.patient_delete, name='patient_delete'),
    path('espace-pro/patients/<int:pk>/consultation/', views_pro.consultation_form, name='consultation_new'),
    path('espace-pro/patients/<int:pk>/consultation/<int:cid>/', views_pro.consultation_form, name='consultation_edit'),
    path('espace-pro/patients/<int:pk>/consultation/<int:cid>/supprimer/', views_pro.consultation_delete, name='consultation_delete'),
    path('espace-pro/patients/<int:pk>/consultation/<int:cid>/partager/', views_pro.ordonnance_share, name='ordonnance_share'),
    path('espace-pro/patients/<int:pk>/documents/', ratelimit('60/h')(views_pro.document_add), name='document_add'),
    path('espace-pro/patients/<int:pk>/documents/<int:did>/', views_pro.document_action, name='document_action'),
]
