from django.urls import path
from . import views

urlpatterns = [
    # ── TEST ──────────────────────────────────────────────────────────────────
    path('test/',                                       views.test_connection),

    # ── AUTH ──────────────────────────────────────────────────────────────────
    path('inscription/',                                views.inscription),
    path('verifier-otp/',                               views.verifier_otp),
    path('connexion/',                                  views.connexion),
    path('renvoyer-otp/',                               views.renvoyer_otp),
    path('mot-de-passe-oublie/',                        views.mot_de_passe_oublie),
    path('verifier-otp-reset/',                         views.verifier_otp_reset),
    path('reinitialiser-pin/',                          views.reinitialiser_pin),
    path('profil/',                                     views.profil),

    # ── VÉHICULES ─────────────────────────────────────────────────────────────
    path('vehicules/',                                  views.vehicules),
    path('vehicules/<int:vehicule_id>/',                views.vehicule_detail),

    # ── CONTRATS ──────────────────────────────────────────────────────────────
    path('contrats/',                                   views.contrats),
    path('contrats/calculer-prime/',                    views.calculer_prime),
    path('contrats/<int:contrat_id>/',                  views.contrat_detail),
    path('contrats/<int:contrat_id>/attestation/',      views.attestation_contrat),
    path('contrats/<int:contrat_id>/renouveler/',       views.renouveler_contrat),

    # ── PAIEMENTS ─────────────────────────────────────────────────────────────
    path('paiements/',                                  views.paiements),
    path('paiements/mobile/',                           views.paiement_mobile),
    path('paiements/<int:paiement_id>/',                views.paiement_detail),

    # ── SINISTRES ─────────────────────────────────────────────────────────────
    path('sinistres/',                                  views.sinistres),
    path('sinistres/<int:sinistre_id>/',                views.sinistre_detail),

    # ── DOCUMENTS ─────────────────────────────────────────────────────────────
    path('documents/',                                  views.documents),
    path('documents/upload/',                           views.documents_upload),
    path('documents/<int:document_id>/',                views.document_detail),

    # ── NOTIFICATIONS ─────────────────────────────────────────────────────────
    path('notifications/',                              views.notifications),
    path('notifications/<int:notif_id>/lire/',          views.marquer_notification_lue),

    # ── IA ────────────────────────────────────────────────────────────────────
    path('ia/verifier-carte-grise/',                    views.ia_verifier_carte_grise),
    path('ia/verifier-photo-vehicule/',                 views.ia_verifier_photo_vehicule),

    # ── ADMIN ─────────────────────────────────────────────────────────────────
    path('admin/dashboard/',                            views.admin_dashboard),
    path('admin/stats/contrats-mois/',                  views.admin_stats_contrats_mois),

    path('admin/utilisateurs/',                         views.admin_utilisateurs),
    path('admin/utilisateurs/<int:user_id>/',           views.admin_utilisateur_detail),

    path('admin/contrats/',                             views.admin_contrats),
    path('admin/contrats/<int:contrat_id>/',            views.admin_contrat_detail),

    path('admin/sinistres/',                            views.admin_sinistres),
    path('admin/sinistres/<int:sinistre_id>/',          views.admin_sinistre_detail),

    path('admin/notifications/envoyer/',                views.admin_envoyer_notification),
    path('admin/notifications/historique/',             views.admin_notifications_historique),
]
