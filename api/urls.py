from django.urls import path
from django.conf import settings
from django.conf.urls.static import static
from . import views

urlpatterns = [

    # ── TEST ──────────────────────────────────────────────────────────────────
    path('test/',                                        views.test_connection),

    # ── AUTH ──────────────────────────────────────────────────────────────────
    path('inscription/',                                 views.inscription),
    path('verifier-otp/',                                views.verifier_otp),
    path('connexion/',                                   views.connexion),
    path('renvoyer-otp/',                                views.renvoyer_otp),
    path('mot-de-passe-oublie/',                         views.mot_de_passe_oublie),
    path('verifier-otp-reset/',                          views.verifier_otp_reset),
    path('reinitialiser-pin/',                           views.reinitialiser_pin),
    path('reinitialiser-mot-de-passe/',                  views.reinitialiser_mot_de_passe),

    # ── PROFIL ────────────────────────────────────────────────────────────────
    path('profil/',                                      views.profil),

    # ── CONNEXION AGENT / ADMIN ───────────────────────────────────────────────
    path('connexion-agent/',                             views.connexion_agent),

    # ── FCM TOKEN ─────────────────────────────────────────────────────────────
    path('update-fcm-token/',                            views.update_fcm_token),

    # ── VÉHICULES ─────────────────────────────────────────────────────────────
    path('vehicules/',                                   views.vehicules),
    path('vehicules/<int:vehicule_id>/',                 views.vehicule_detail),

    # ── CONTRATS ──────────────────────────────────────────────────────────────
    path('contrats/',                                    views.contrats),
    path('contrats/calculer-prime/',                     views.calculer_prime),
    path('contrats/<int:contrat_id>/',                   views.contrat_detail),
    path('contrats/<int:contrat_id>/attestation/',       views.attestation_contrat),
    path('contrats/<int:contrat_id>/renouveler/',        views.renouveler_contrat),

    # ── PAIEMENTS ─────────────────────────────────────────────────────────────
    # ⚠️  ORDRE IMPORTANT : les routes spécifiques avant <int:paiement_id>
    path('paiements/',                                   views.paiements),
    path('paiements/mobile/',                            views.paiement_mobile),
    path('paiements/webhook/',                           views.webhook_paiement),           # ✅ AJOUT
    path('paiements/statut/<str:reference>/',            views.verifier_statut_paiement),   # ✅ AJOUT
    path('paiements/annuler/<str:reference>/',           views.annuler_paiement),           # ✅ AJOUT
    path('paiements/<int:paiement_id>/',                 views.paiement_detail),
    path('paiements/confirmer/<str:reference>/', views.confirmer_paiement_manuel),
    path('paiements/pin/<str:reference>/', views.soumettre_pin),
    # ── SINISTRES ─────────────────────────────────────────────────────────────
    path('sinistres/',                                   views.sinistres),
    path('sinistres/<int:sinistre_id>/',                 views.sinistre_detail),

    # ── DOCUMENTS ─────────────────────────────────────────────────────────────
    path('documents/',                                   views.documents),
    path('documents/upload/',                            views.documents_upload),
    path('documents/<int:document_id>/',                 views.document_detail),

    # ── NOTIFICATIONS ─────────────────────────────────────────────────────────
    path('notifications/',                               views.notifications),
    path('notifications/<int:notif_id>/lire/',           views.marquer_notification_lue),

    # ── IA GEMINI ─────────────────────────────────────────────────────────────
    path('ia/verifier-carte-grise/',                     views.ia_verifier_carte_grise),
    path('ia/verifier-photo-vehicule/',                  views.ia_verifier_photo_vehicule),

    # ── ADMIN — DASHBOARD ─────────────────────────────────────────────────────
    path('admin/dashboard/',                             views.admin_dashboard),
    path('admin/stats/contrats-mois/',                   views.admin_stats_contrats_mois),

    # ── ADMIN — UTILISATEURS ──────────────────────────────────────────────────
    path('admin/utilisateurs/',                          views.admin_utilisateurs),
    path('admin/utilisateurs/<int:user_id>/',            views.admin_utilisateur_detail),

    # ── ADMIN — CONTRATS ──────────────────────────────────────────────────────
    path('admin/contrats/',                              views.admin_contrats),
    path('admin/contrats/<int:contrat_id>/',             views.admin_contrat_detail),

    # ── ADMIN — SINISTRES ─────────────────────────────────────────────────────
    path('admin/sinistres/',                             views.admin_sinistres),
    path('admin/sinistres/<int:sinistre_id>/',           views.admin_sinistre_detail),

    # ── ADMIN — NOTIFICATIONS ─────────────────────────────────────────────────
    path('admin/notifications/envoyer/',                 views.admin_envoyer_notification),
    path('admin/notifications/historique/',              views.admin_notifications_historique),

    # ── ADMIN — TARIFS & EXPORT ───────────────────────────────────────────────
    path('admin/tarifs/',                                views.admin_tarifs),
    path('admin/export/<str:type_export>/',              views.admin_export),

    # ── AGENT — CONNEXION ─────────────────────────────────────────────────────
    path('agent/connexion/',                             views.connexion_agent),

    # ── AGENT — CONTRATS ──────────────────────────────────────────────────────
    path('agent/contrats/',                              views.agent_contrats),
    path('agent/contrats/<int:contrat_id>/',             views.agent_contrat_detail),

    # ── AGENT — MESSAGES ──────────────────────────────────────────────────────
    path('agent/messages/envoyer/',                      views.agent_envoyer_message),
    path('agent/messages/client/<int:client_id>/',       views.agent_messages_client),
    path('agent/messages/<int:client_id>/',              views.agent_messages_client),

    # ── AGENT — SINISTRES ─────────────────────────────────────────────────────
    path('agent/sinistres/',                             views.agent_sinistres),
    path('agent/sinistres/<int:sinistre_id>/',           views.agent_sinistre_detail),

    # ── EXPERT — SINISTRES ────────────────────────────────────────────────────
    path('expert/sinistres/',                            views.expert_sinistres),
    path('expert/sinistres/<int:sinistre_id>/',          views.expert_sinistre_detail),
    path('expert/sinistres/<int:sinistre_id>/rapport/',  views.expert_soumettre_rapport),
    path('expert/sinistres/<int:sinistre_id>/rdv/',      views.expert_planifier_rdv),
    path('expert/sinistres/<int:sinistre_id>/cloturer/', views.expert_cloturer),

    # ── CHAT IA ───────────────────────────────────────────────────────────────
    path('chat/',                                        views.chat),

] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)