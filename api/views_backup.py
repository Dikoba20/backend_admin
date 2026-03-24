from rest_framework.decorators import api_view
from rest_framework.response import Response
from django.contrib.auth.hashers import check_password, make_password
from django.utils import timezone
from django.db import IntegrityError
from django.core.files.storage import default_storage
from django.core.files.base    import ContentFile
from datetime import timedelta, date
import random, jwt, uuid, io, base64, requests as req_lib
from django.conf import settings
from django.http import HttpResponse

import qrcode
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.units import cm
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image as RLImage
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT

from .models import Utilisateur, Vehicule, Contrat, Paiement, Sinistre, Document, Notification
from .serializers import (
    UtilisateurSerializer, InscriptionSerializer,
    ConnexionSerializer, OTPVerificationSerializer,
    ReinitialisationPinSerializer,
    VehiculeSerializer, VehiculeCreateSerializer,
    ContratSerializer, ContratCreateSerializer,
    PaiementSerializer, PaiementCreateSerializer, PaiementMobileSerializer,
    SinistreSerializer, SinistreCreateSerializer,
    DocumentSerializer, NotificationSerializer,
)


# ── HELPERS ───────────────────────────────────────────────────────────────────

def generer_otp():
    return str(random.randint(100000, 999999))

def generer_token(user):
    payload = {
        'user_id':   user.id,
        'telephone': user.telephone,
        'role':      user.role,
        'exp':       timezone.now() + timedelta(days=7),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm='HS256')

def get_user_from_token(request):
    auth = request.headers.get('Authorization', '')
    if not auth.startswith('Bearer '):
        return None, Response({'success': False, 'message': 'Token manquant.'}, status=401)
    token = auth.split(' ')[1]
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=['HS256'])
        user = Utilisateur.objects.get(id=payload['user_id'])
        return user, None
    except jwt.ExpiredSignatureError:
        return None, Response({'success': False, 'message': 'Token expire.'}, status=401)
    except (jwt.InvalidTokenError, Utilisateur.DoesNotExist):
        return None, Response({'success': False, 'message': 'Token invalide.'}, status=401)

def creer_notification(utilisateur, titre, message, type_notif='INFO', lien=None):
    try:
        Notification.objects.create(
            utilisateur=utilisateur,
            titre=titre,
            message=message,
            type_notif=type_notif,
            lien_action=lien or '',
        )
    except Exception:
        pass

APP_METHODE_MAP = {
    'bankily': 'MASRVI',   # ✅ Oracle accepte MASRVI
    'masrvi':  'MASRVI',
    'sedad':   'MASRVI',
    'bimbank':  'MASRVI',
    'click':   'MASRVI',
    'rasdi':   'MASRVI',
}


# ══════════════════════════════════════════════════════
# BARÈME DE CALCUL DE PRIME (Mauritanie)
# ══════════════════════════════════════════════════════

def calculer_prime_mauritanie(puissance_cv, nombre_places, type_assurance, duree_mois):
    """
    Calcule la prime d'assurance selon le barème mauritanien.

    Formule :
        prime = (tarif_cv + supplement_places) × coef_type × coef_duree

    Barème puissance fiscale (base annuelle MRU) :
        ≤ 7 CV       →  8 000 MRU
        8 à 10 CV    → 12 000 MRU
        11 à 15 CV   → 18 000 MRU
        > 15 CV      → 25 000 MRU

    Supplément nombre de places (annuel MRU) :
        ≤ 5 places   →      0 MRU
        6 à 9 places →  2 000 MRU
        > 9 places   →  5 000 MRU

    Coefficient type d'assurance :
        Responsabilité Civile → × 1.0
        Tous Risques          → × 2.5

    Coefficient durée :
        3 mois  → × 0.30
        6 mois  → × 0.55
        12 mois → × 1.00
    """

    # ── Tarif de base selon puissance fiscale ─────────────────────────────────
    cv = int(puissance_cv or 7)
    if cv <= 7:
        tarif_cv = 8_000
    elif cv <= 10:
        tarif_cv = 12_000
    elif cv <= 15:
        tarif_cv = 18_000
    else:
        tarif_cv = 25_000

    # ── Supplément selon nombre de places ─────────────────────────────────────
    places = int(nombre_places or 5)
    if places <= 5:
        supplement_places = 0
    elif places <= 9:
        supplement_places = 2_000
    else:
        supplement_places = 5_000

    # ── Coefficient type d'assurance ──────────────────────────────────────────
    coef_type = 2.5 if type_assurance == 'TOUS_RISQUES' else 1.0

    # ── Coefficient durée ─────────────────────────────────────────────────────
    coefs_duree = {3: 0.30, 6: 0.55, 12: 1.00}
    coef_duree  = coefs_duree.get(int(duree_mois), 1.00)

    # ── Calcul final ──────────────────────────────────────────────────────────
    prime = round((tarif_cv + supplement_places) * coef_type * coef_duree, 2)

    return prime, {
        'tarif_cv':         tarif_cv,
        'supplement_places': supplement_places,
        'coef_type':        coef_type,
        'coef_duree':       coef_duree,
        'puissance_cv':     cv,
        'nombre_places':    places,
    }


# ── AUTH ──────────────────────────────────────────────────────────────────────

@api_view(['GET'])
def test_connection(request):
    return Response({'message': 'AssurAncy API OK !'})


# ══════════════════════════════════════════════════════
# IA — VÉRIFICATION CARTE GRISE (proxy Django → Claude)
# POST /ia/verifier-carte-grise/
# ══════════════════════════════════════════════════════
@api_view(['POST'])
def ia_verifier_carte_grise(request):
    user, err = get_user_from_token(request)
    if err:
        return err

    image_base64 = request.data.get('image_base64')
    if not image_base64:
        return Response({'success': False, 'message': 'image_base64 requis.'}, status=400)

    api_key = getattr(settings, 'ANTHROPIC_API_KEY', '')
    if not api_key:
        return Response({'success': False, 'message': 'Clé API Anthropic non configurée.'}, status=500)

    try:
        resp = req_lib.post(
            'https://api.anthropic.com/v1/messages',
            headers={
                'x-api-key': api_key,
                'anthropic-version': '2023-06-01',
                'content-type': 'application/json',
            },
            json={
                'model': 'claude-opus-4-5',
                'max_tokens': 1000,
                'messages': [{
                    'role': 'user',
                    'content': [
                        {
                            'type': 'image',
                            'source': {'type': 'base64', 'media_type': 'image/jpeg', 'data': image_base64},
                        },
                        {
                            'type': 'text',
                            'text': (
                                'Analyse cette image et réponds UNIQUEMENT en JSON valide sans aucun texte avant ou après.\n\n'
                                'Vérifie si c\'est une carte grise mauritanienne (Certificat d\'Immatriculation de Véhicule).\n'
                                'Une carte grise mauritanienne valide contient : "REPUBLIQUE ISLAMIQUE DE MAURITANIE" ou texte arabe équivalent, '
                                '"CERTIFICAT D\'IMMATRICULATION" ou "بطاقة تسجيل السيارة", fond bleu/jaune, numéro d\'immatriculation, VIN/châssis.\n\n'
                                'Format JSON attendu:\n'
                                '{\n'
                                '  "valide": true ou false,\n'
                                '  "message": "explication courte en français",\n'
                                '  "donnees": {\n'
                                '    "immatriculation": "valeur ou null",\n'
                                '    "chassis": "valeur ou null",\n'
                                '    "proprietaire": "valeur ou null",\n'
                                '    "marque": "valeur ou null",\n'
                                '    "type": "valeur ou null",\n'
                                '    "genre": "valeur ou null",\n'
                                '    "energie": "ESSENCE ou DIESEL ou ELECTRIQUE ou HYBRIDE ou null",\n'
                                '    "puissance_cv": nombre ou null,\n'
                                '    "nombre_places": nombre ou null,\n'
                                '    "couleur": "valeur ou null",\n'
                                '    "annee": nombre ou null\n'
                                '  }\n'
                                '}\n'
                                'Si ce n\'est PAS une carte grise, mets "donnees": null.'
                            )
                        }
                    ]
                }]
            },
            timeout=30,
        )
        if resp.status_code == 200:
            data    = resp.json()
            text    = data['content'][0]['text']
            clean   = text.replace('```json', '').replace('```', '').strip()
            import json as _json
            result  = _json.loads(clean)
            return Response({'success': True, **result})
        else:
            return Response({'success': False, 'valide': False,
                             'message': f'Erreur Claude API: {resp.status_code}', 'donnees': None})
    except Exception as e:
        return Response({'success': False, 'valide': False,
                         'message': f'Erreur: {str(e)}', 'donnees': None})


# ══════════════════════════════════════════════════════
# IA — VÉRIFICATION PHOTO VÉHICULE (proxy Django → Claude)
# POST /ia/verifier-photo-vehicule/
# ══════════════════════════════════════════════════════
@api_view(['POST'])
def ia_verifier_photo_vehicule(request):
    user, err = get_user_from_token(request)
    if err:
        return err

    image_base64 = request.data.get('image_base64')
    if not image_base64:
        return Response({'success': False, 'message': 'image_base64 requis.'}, status=400)

    api_key = getattr(settings, 'ANTHROPIC_API_KEY', '')
    if not api_key:
        return Response({'success': False, 'message': 'Clé API Anthropic non configurée.'}, status=500)

    try:
        resp = req_lib.post(
            'https://api.anthropic.com/v1/messages',
            headers={
                'x-api-key': api_key,
                'anthropic-version': '2023-06-01',
                'content-type': 'application/json',
            },
            json={
                'model': 'claude-opus-4-5',
                'max_tokens': 300,
                'messages': [{
                    'role': 'user',
                    'content': [
                        {
                            'type': 'image',
                            'source': {'type': 'base64', 'media_type': 'image/jpeg', 'data': image_base64},
                        },
                        {
                            'type': 'text',
                            'text': 'Réponds UNIQUEMENT en JSON. Vérifie si cette image montre clairement un véhicule automobile (voiture, SUV, pick-up, camion...). Format: {"valide": true ou false, "message": "explication courte en français"}'
                        }
                    ]
                }]
            },
            timeout=30,
        )
        if resp.status_code == 200:
            data   = resp.json()
            text   = data['content'][0]['text']
            clean  = text.replace('```json', '').replace('```', '').strip()
            import json as _json
            result = _json.loads(clean)
            return Response({'success': True, **result})
        else:
            return Response({'success': False, 'valide': False,
                             'message': f'Erreur Claude API: {resp.status_code}'})
    except Exception as e:
        return Response({'success': False, 'valide': False, 'message': f'Erreur: {str(e)}'})


@api_view(['POST'])
def inscription(request):
    serializer = InscriptionSerializer(data=request.data)
    if not serializer.is_valid():
        return Response({'success': False, 'errors': serializer.errors}, status=400)
    data       = serializer.validated_data
    otp        = generer_otp()
    otp_expiry = timezone.now() + timedelta(minutes=5)
    try:
        user = Utilisateur.objects.create(
            nom         = data['nom'],
            prenom      = data['prenom'],
            telephone   = data['telephone'],
            nni         = data.get('nni', ''),
            email       = data.get('email', ''),
            code_pin    = make_password(data['code_pin']),
            otp_code    = otp,
            otp_expiry  = otp_expiry,
            otp_verifie = 0,
            statut      = 'INACTIF',
            role        = 'CLIENT',
        )
    except IntegrityError:
        return Response({'success': False, 'message': 'Ce numero ou NNI est deja utilise.'}, status=400)
    print(f"=== OTP INSCRIPTION pour {data['telephone']} : {otp} ===")
    return Response({
        'success':   True,
        'message':   'Compte cree. Verifiez votre telephone.',
        'otp_debug': otp,
        'user_id':   user.id,
    }, status=201)


@api_view(['POST'])
def verifier_otp(request):
    serializer = OTPVerificationSerializer(data=request.data)
    if not serializer.is_valid():
        return Response({'success': False, 'errors': serializer.errors}, status=400)
    telephone = serializer.validated_data['telephone']
    otp_saisi = serializer.validated_data['otp_code']
    try:
        user = Utilisateur.objects.get(telephone=telephone)
    except Utilisateur.DoesNotExist:
        return Response({'success': False, 'message': 'Utilisateur non trouve.'}, status=404)
    if user.otp_verifie == 1:
        return Response({'success': False, 'message': 'OTP deja utilise.'}, status=400)
    if user.otp_code != otp_saisi:
        return Response({'success': False, 'message': 'Code OTP incorrect.'}, status=400)
    if timezone.now() > user.otp_expiry:
        return Response({'success': False, 'message': 'Code OTP expire.'}, status=400)
    user.otp_verifie = 1
    user.statut      = 'ACTIF'
    user.save()
    token = generer_token(user)
    return Response({'success': True, 'message': 'Compte active !', 'token': token, 'user': UtilisateurSerializer(user).data})


@api_view(['POST'])
def connexion(request):
    serializer = ConnexionSerializer(data=request.data)
    if not serializer.is_valid():
        return Response({'success': False, 'errors': serializer.errors}, status=400)
    telephone = serializer.validated_data['telephone']
    code_pin  = serializer.validated_data['code_pin']
    try:
        user = Utilisateur.objects.get(telephone=telephone)
    except Utilisateur.DoesNotExist:
        return Response({'success': False, 'message': 'Numero non trouve.'}, status=404)
    if user.statut == 'INACTIF':
        return Response({'success': False, 'message': 'Compte non verifie.'}, status=403)
    if user.statut == 'SUSPENDU':
        return Response({'success': False, 'message': 'Compte suspendu.'}, status=403)
    if not check_password(code_pin, user.code_pin):
        return Response({'success': False, 'message': 'Code PIN incorrect.'}, status=401)
    token = generer_token(user)
    return Response({'success': True, 'message': 'Connexion reussie !', 'token': token, 'user': UtilisateurSerializer(user).data})


@api_view(['POST'])
def renvoyer_otp(request):
    telephone = request.data.get('telephone')
    if not telephone:
        return Response({'success': False, 'message': 'Telephone requis.'}, status=400)
    try:
        user = Utilisateur.objects.get(telephone=telephone)
    except Utilisateur.DoesNotExist:
        return Response({'success': False, 'message': 'Utilisateur non trouve.'}, status=404)
    otp              = generer_otp()
    user.otp_code    = otp
    user.otp_expiry  = timezone.now() + timedelta(minutes=5)
    user.otp_verifie = 0
    user.save()
    print(f"=== NOUVEAU OTP pour {telephone} : {otp} ===")
    return Response({'success': True, 'message': 'Nouveau OTP envoye.', 'otp_debug': otp})


@api_view(['POST'])
def mot_de_passe_oublie(request):
    telephone = request.data.get('telephone', '').strip()
    email     = request.data.get('email', '').strip()
    if not telephone and not email:
        return Response({'success': False, 'message': 'Telephone ou email requis.'}, status=400)
    user = None
    if telephone:
        try:
            user = Utilisateur.objects.get(telephone=telephone)
        except Utilisateur.DoesNotExist:
            pass
    if user is None and email:
        try:
            user = Utilisateur.objects.get(email=email)
        except Utilisateur.DoesNotExist:
            pass
    if user is None:
        return Response({'success': False, 'message': 'Aucun compte trouve.'}, status=404)
    otp              = generer_otp()
    user.otp_code    = otp
    user.otp_expiry  = timezone.now() + timedelta(minutes=5)
    user.otp_verifie = 0
    user.save()
    print(f"=== OTP RESET PIN pour {user.telephone} : {otp} ===")
    return Response({'success': True, 'message': 'Code envoye.', 'telephone': user.telephone, 'otp_debug': otp})


@api_view(['POST'])
def verifier_otp_reset(request):
    telephone = request.data.get('telephone', '').strip()
    otp_saisi = request.data.get('otp_code', '').strip()
    if not telephone or not otp_saisi:
        return Response({'success': False, 'message': 'Telephone et OTP requis.'}, status=400)
    try:
        user = Utilisateur.objects.get(telephone=telephone)
    except Utilisateur.DoesNotExist:
        return Response({'success': False, 'message': 'Utilisateur non trouve.'}, status=404)
    if user.otp_code != otp_saisi:
        return Response({'success': False, 'message': 'Code OTP incorrect.'}, status=400)
    if timezone.now() > user.otp_expiry:
        return Response({'success': False, 'message': 'Code OTP expire.'}, status=400)
    user.otp_verifie = 1
    user.save()
    reset_token = jwt.encode({
        'user_id': user.id, 'telephone': user.telephone,
        'action': 'reset_pin', 'exp': timezone.now() + timedelta(minutes=10),
    }, settings.SECRET_KEY, algorithm='HS256')
    return Response({'success': True, 'message': 'OTP verifie.', 'reset_token': reset_token})


@api_view(['POST'])
def reinitialiser_pin(request):
    serializer = ReinitialisationPinSerializer(data=request.data)
    if not serializer.is_valid():
        return Response({'success': False, 'errors': serializer.errors}, status=400)
    reset_token   = serializer.validated_data['reset_token']
    nouveau_pin   = serializer.validated_data['nouveau_pin']
    confirmer_pin = serializer.validated_data['confirmer_pin']
    if nouveau_pin != confirmer_pin:
        return Response({'success': False, 'message': 'Les codes PIN ne correspondent pas.'}, status=400)
    try:
        payload = jwt.decode(reset_token, settings.SECRET_KEY, algorithms=['HS256'])
        if payload.get('action') != 'reset_pin':
            raise jwt.InvalidTokenError()
    except jwt.ExpiredSignatureError:
        return Response({'success': False, 'message': 'Token expire.'}, status=401)
    except jwt.InvalidTokenError:
        return Response({'success': False, 'message': 'Token invalide.'}, status=401)
    try:
        user = Utilisateur.objects.get(id=payload['user_id'])
    except Utilisateur.DoesNotExist:
        return Response({'success': False, 'message': 'Utilisateur non trouve.'}, status=404)
    user.code_pin = make_password(nouveau_pin)
    user.save()
    return Response({'success': True, 'message': 'Code PIN reinitialise avec succes.'})


# ── PROFIL ────────────────────────────────────────────────────────────────────

@api_view(['GET', 'PUT'])
def profil(request):
    user, err = get_user_from_token(request)
    if err:
        return err
    if request.method == 'GET':
        return Response({'success': True, 'user': UtilisateurSerializer(user).data})
    for field in ['nom', 'prenom', 'email', 'adresse', 'photo_url', 'langue']:
        if field in request.data:
            setattr(user, field, request.data[field])
    user.save()
    return Response({'success': True, 'message': 'Profil mis a jour.', 'user': UtilisateurSerializer(user).data})


# ── VEHICULES ─────────────────────────────────────────────────────────────────

@api_view(['GET', 'POST'])
def vehicules(request):
    user, err = get_user_from_token(request)
    if err:
        return err
    if request.method == 'GET':
        qs = Vehicule.objects.filter(utilisateur=user)
        return Response({'success': True, 'vehicules': VehiculeSerializer(qs, many=True).data})
    serializer = VehiculeCreateSerializer(data=request.data)
    if not serializer.is_valid():
        return Response({'success': False, 'errors': serializer.errors}, status=400)
    data = serializer.validated_data
    try:
        vehicule = Vehicule.objects.create(
            utilisateur     = user,
            marque          = data['marque'],
            modele          = data['modele'],
            annee           = data['annee'],
            immatriculation = data['immatriculation'],
            numero_chassis  = data['numero_chassis'],
            valeur_venale   = data.get('valeur_venale'),
            couleur         = data.get('couleur', ''),
            energie         = data.get('energie', ''),
            photo_url       = data.get('photo_url', ''),
            carte_grise_url = data.get('carte_grise_url', ''),
            statut          = 'ACTIF',
        )
    except IntegrityError:
        return Response({'success': False, 'message': 'Immatriculation ou chassis deja utilise.'}, status=400)
    return Response({'success': True, 'message': 'Vehicule ajoute.', 'vehicule': VehiculeSerializer(vehicule).data}, status=201)


@api_view(['GET', 'PUT', 'DELETE'])
def vehicule_detail(request, vehicule_id):
    user, err = get_user_from_token(request)
    if err:
        return err
    try:
        vehicule = Vehicule.objects.get(id=vehicule_id, utilisateur=user)
    except Vehicule.DoesNotExist:
        return Response({'success': False, 'message': 'Vehicule non trouve.'}, status=404)
    if request.method == 'GET':
        return Response({'success': True, 'vehicule': VehiculeSerializer(vehicule).data})
    if request.method == 'PUT':
        for field in ['marque', 'modele', 'annee', 'couleur', 'energie', 'photo_url', 'carte_grise_url', 'valeur_venale']:
            if field in request.data:
                setattr(vehicule, field, request.data[field])
        vehicule.save()
        return Response({'success': True, 'message': 'Vehicule mis a jour.', 'vehicule': VehiculeSerializer(vehicule).data})
    vehicule.statut = 'INACTIF'
    vehicule.save()
    return Response({'success': True, 'message': 'Vehicule desactive.'})


# ── CONTRATS ──────────────────────────────────────────────────────────────────

@api_view(['GET', 'POST'])
def contrats(request):
    user, err = get_user_from_token(request)
    if err:
        return err
    if request.method == 'GET':
        qs = Contrat.objects.filter(utilisateur=user).order_by('-date_souscription')
        return Response({'success': True, 'contrats': ContratSerializer(qs, many=True).data})

    data = request.data.copy()
    date_debut = date.today()
    duree_mois = int(data.get('duree_mois', 12))
    date_fin   = date_debut.replace(
        month=((date_debut.month - 1 + duree_mois) % 12) + 1,
        year=date_debut.year + (date_debut.month - 1 + duree_mois) // 12
    )
    data['date_debut'] = date_debut.isoformat()
    data['date_fin']   = date_fin.isoformat()

    serializer = ContratCreateSerializer(data=data)
    if not serializer.is_valid():
        return Response({'success': False, 'errors': serializer.errors}, status=400)
    vdata = serializer.validated_data
    try:
        vehicule = Vehicule.objects.get(id=vdata['vehicule_id'], utilisateur=user)
    except Vehicule.DoesNotExist:
        return Response({'success': False, 'message': 'Vehicule non trouve.'}, status=404)
    contrat = Contrat.objects.create(
        numero_contrat = '',
        utilisateur    = user,
        vehicule       = vehicule,
        type_assurance = vdata['type_assurance'],
        duree_mois     = vdata['duree_mois'],
        prime_montant  = vdata['prime_montant'],
        date_debut     = vdata['date_debut'],
        date_fin       = vdata['date_fin'],
        signature_url  = vdata.get('signature_url', ''),
        statut         = 'EN_ATTENTE',
    )
    return Response({'success': True, 'message': 'Contrat cree.', 'contrat': ContratSerializer(contrat).data}, status=201)


# ══════════════════════════════════════════════════════
# CALCUL DE PRIME — Barème Mauritanien
# ══════════════════════════════════════════════════════

@api_view(['POST'])
def calculer_prime(request):
    user, err = get_user_from_token(request)
    if err:
        return err

    type_assurance = request.data.get('type_assurance', 'TIERS')
    vehicule_id    = request.data.get('vehicule_id')
    duree_mois     = int(request.data.get('duree_mois', 12))

    # Validation durée
    if duree_mois not in [3, 6, 12]:
        return Response({
            'success': False,
            'message': 'Durée invalide. Choisissez 3, 6 ou 12 mois.'
        }, status=400)

    try:
        vehicule = Vehicule.objects.get(id=vehicule_id, utilisateur=user)
    except Vehicule.DoesNotExist:
        return Response({'success': False, 'message': 'Vehicule non trouve.'}, status=404)

    # Récupérer puissance et places depuis le véhicule
    puissance_cv   = getattr(vehicule, 'puissance_cv',   7)
    nombre_places  = getattr(vehicule, 'nombre_places',  5)

    prime, detail = calculer_prime_mauritanie(
        puissance_cv   = puissance_cv,
        nombre_places  = nombre_places,
        type_assurance = type_assurance,
        duree_mois     = duree_mois,
    )

    return Response({
        'success':       True,
        'prime_montant': prime,
        'detail': {
            'puissance_cv':      detail['puissance_cv'],
            'nombre_places':     detail['nombre_places'],
            'tarif_cv':          detail['tarif_cv'],
            'supplement_places': detail['supplement_places'],
            'coef_type':         detail['coef_type'],
            'coef_duree':        detail['coef_duree'],
            'type_assurance':    type_assurance,
            'duree_mois':        duree_mois,
        }
    })


@api_view(['GET', 'PUT'])
def contrat_detail(request, contrat_id):
    user, err = get_user_from_token(request)
    if err:
        return err
    try:
        contrat = Contrat.objects.get(id=contrat_id, utilisateur=user)
    except Contrat.DoesNotExist:
        return Response({'success': False, 'message': 'Contrat non trouve.'}, status=404)
    if request.method == 'GET':
        return Response({'success': True, 'contrat': ContratSerializer(contrat).data})
    for field in ['statut', 'signature_url', 'attestation_pdf_url', 'qr_code_data']:
        if field in request.data:
            setattr(contrat, field, request.data[field])
    contrat.save()
    return Response({'success': True, 'message': 'Contrat mis a jour.', 'contrat': ContratSerializer(contrat).data})


# ── ATTESTATION PDF ───────────────────────────────────────────────────────────

@api_view(['GET'])
def attestation_contrat(request, contrat_id):
    user, err = get_user_from_token(request)
    if err:
        return err
    try:
        contrat = Contrat.objects.get(id=contrat_id, utilisateur=user)
    except Contrat.DoesNotExist:
        return Response({'success': False, 'message': 'Contrat non trouve.'}, status=404)

    # ── Générer QR Code ───────────────────────────────────────────────────────
    qr_data = (
        f"ASSURANCY|{contrat.numero_contrat}"
        f"|{contrat.vehicule.immatriculation}"
        f"|{contrat.type_assurance}"
        f"|{contrat.date_debut}|{contrat.date_fin}|{contrat.statut}"
    )
    qr_img    = qrcode.make(qr_data)
    qr_buffer = io.BytesIO()
    qr_img.save(qr_buffer, format='PNG')
    qr_buffer.seek(0)

    # ── Couleurs ──────────────────────────────────────────────────────────────
    BLEU      = colors.HexColor('#1535A8')
    BLEU2     = colors.HexColor('#1A56DB')
    GRIS_FOND = colors.HexColor('#F0F4FF')
    NOIR      = colors.HexColor('#1A1A2E')
    GRIS_TXT  = colors.HexColor('#8492A6')
    BORDURE   = colors.HexColor('#E2E8F0')
    VERT      = colors.HexColor('#16A34A')

    # ── Styles ────────────────────────────────────────────────────────────────
    def style(name, **kw):
        return ParagraphStyle(name, **kw)

    s_header     = style('h', fontSize=20, textColor=colors.white, alignment=TA_CENTER, fontName='Helvetica-Bold')
    s_subheader  = style('sh', fontSize=10, textColor=colors.white, alignment=TA_CENTER, fontName='Helvetica')
    s_section    = style('sec', fontSize=10, textColor=colors.white, fontName='Helvetica-Bold')
    s_label      = style('lbl', fontSize=8,  textColor=GRIS_TXT, fontName='Helvetica')
    s_value      = style('val', fontSize=10, textColor=NOIR, fontName='Helvetica-Bold')
    s_mention    = style('men', fontSize=8,  textColor=GRIS_TXT, fontName='Helvetica', leading=13)
    s_footer     = style('ftr', fontSize=8,  textColor=colors.white, alignment=TA_CENTER, fontName='Helvetica')
    s_contrat_no = style('cno', fontSize=13, textColor=BLEU, fontName='Helvetica-Bold')
    s_statut     = style('sta', fontSize=12, textColor=VERT, fontName='Helvetica-Bold', alignment=TA_RIGHT)

    vehicule       = contrat.vehicule
    type_assurance = 'Tous Risques' if contrat.type_assurance == 'TOUS_RISQUES' else 'Tiers'

    # ── Construction PDF ──────────────────────────────────────────────────────
    buffer = io.BytesIO()
    doc    = SimpleDocTemplate(buffer, pagesize=A4,
                               topMargin=1*cm, bottomMargin=1*cm,
                               leftMargin=1.5*cm, rightMargin=1.5*cm)

    W = 18*cm

    def section_header(titre):
        t = Table([[Paragraph(f'  {titre}', s_section)]], colWidths=[W])
        t.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (-1,-1), BLEU2),
            ('ROWPADDING', (0,0), (-1,-1), 7),
        ]))
        return t

    def info_table(rows):
        t = Table(rows, colWidths=[3.5*cm, 5.5*cm, 3.5*cm, 5.5*cm])
        t.setStyle(TableStyle([
            ('BACKGROUND',  (0,0), (-1,-1), colors.white),
            ('ROWPADDING',  (0,0), (-1,-1), 8),
            ('LINEBELOW',   (0,0), (-1,-2), 0.5, BORDURE),
            ('BOX',         (0,0), (-1,-1), 0.5, BORDURE),
        ]))
        return t

    elems = []

    # HEADER
    t = Table([[Paragraph('ASSURANCY', s_header)]], colWidths=[W])
    t.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,-1),BLEU), ('ROWPADDING',(0,0),(-1,-1),14)]))
    elems.append(t)
    elems.append(Spacer(1, 0.2*cm))

    t = Table([[Paragraph("ATTESTATION D'ASSURANCE AUTOMOBILE", s_subheader)]], colWidths=[W])
    t.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,-1),BLEU2), ('ROWPADDING',(0,0),(-1,-1),8)]))
    elems.append(t)
    elems.append(Spacer(1, 0.4*cm))

    # N° CONTRAT
    t = Table([[
        Paragraph(f'N° Police : {contrat.numero_contrat}', s_contrat_no),
        Paragraph(f'Statut : {contrat.statut}', s_statut),
    ]], colWidths=[10*cm, 8*cm])
    t.setStyle(TableStyle([
        ('BACKGROUND', (0,0),(-1,-1), GRIS_FOND),
        ('ROWPADDING', (0,0),(-1,-1), 10),
        ('BOX',        (0,0),(-1,-1), 0.5, BORDURE),
    ]))
    elems.append(t)
    elems.append(Spacer(1, 0.4*cm))

    # ASSURÉ
    elems.append(section_header("INFORMATIONS DE L'ASSURÉ"))
    elems.append(Spacer(1, 0.2*cm))
    elems.append(info_table([
        [Paragraph('Nom complet', s_label), Paragraph(f'{user.prenom} {user.nom}', s_value),
         Paragraph('Téléphone',   s_label), Paragraph(user.telephone, s_value)],
        [Paragraph('NNI',         s_label), Paragraph(user.nni or '—', s_value),
         Paragraph('Email',       s_label), Paragraph(user.email or '—', s_value)],
    ]))
    elems.append(Spacer(1, 0.4*cm))

    # VÉHICULE
    elems.append(section_header('DESCRIPTION DU VÉHICULE'))
    elems.append(Spacer(1, 0.2*cm))
    elems.append(info_table([
        [Paragraph('Marque',          s_label), Paragraph(vehicule.marque, s_value),
         Paragraph('Modèle',          s_label), Paragraph(vehicule.modele, s_value)],
        [Paragraph('Immatriculation', s_label), Paragraph(vehicule.immatriculation, s_value),
         Paragraph('Année',           s_label), Paragraph(str(vehicule.annee), s_value)],
        [Paragraph('N° Châssis',      s_label), Paragraph(vehicule.numero_chassis, s_value),
         Paragraph('Énergie',         s_label), Paragraph(vehicule.energie or '—', s_value)],
        [Paragraph('Puissance',       s_label), Paragraph(f'{getattr(vehicule, "puissance_cv", "—")} CV', s_value),
         Paragraph('Nb. Places',      s_label), Paragraph(str(getattr(vehicule, "nombre_places", "—")), s_value)],
    ]))
    elems.append(Spacer(1, 0.4*cm))

    # CONTRAT
    elems.append(section_header('CONDITIONS DU CONTRAT'))
    elems.append(Spacer(1, 0.2*cm))
    elems.append(info_table([
        [Paragraph("Type d'assurance", s_label), Paragraph(type_assurance, s_value),
         Paragraph('Prime totale',     s_label), Paragraph(f'{contrat.prime_montant} MRU', s_value)],
        [Paragraph("Date d'effet",     s_label), Paragraph(str(contrat.date_debut), s_value),
         Paragraph("Date d'expiration",s_label), Paragraph(str(contrat.date_fin), s_value)],
        [Paragraph('Durée',            s_label), Paragraph(f'{contrat.duree_mois} mois', s_value),
         Paragraph('Usage',            s_label), Paragraph('PERSONNEL', s_value)],
    ]))
    elems.append(Spacer(1, 0.4*cm))

    # GARANTIES
    elems.append(section_header('GARANTIES ACCORDÉES'))
    elems.append(Spacer(1, 0.2*cm))
    garanties = [
        ['Responsabilité Civile (R.C)', '✓'],
        ['Défense et Recours',           '✓'],
        ['Dommages',                     '✓' if contrat.type_assurance == 'TOUS_RISQUES' else '—'],
        ['Incendie',                     '✓' if contrat.type_assurance == 'TOUS_RISQUES' else '—'],
        ['Vol',                          '✓' if contrat.type_assurance == 'TOUS_RISQUES' else '—'],
        ['Bris de glaces',               '✓' if contrat.type_assurance == 'TOUS_RISQUES' else '—'],
    ]
    g_rows = [[Paragraph(g[0], s_label), Paragraph(g[1], s_value)] for g in garanties]
    gt = Table(g_rows, colWidths=[14*cm, 4*cm])
    gt.setStyle(TableStyle([
        ('BACKGROUND',  (0,0), (-1,-1), colors.white),
        ('ROWPADDING',  (0,0), (-1,-1), 7),
        ('LINEBELOW',   (0,0), (-1,-2), 0.5, BORDURE),
        ('BOX',         (0,0), (-1,-1), 0.5, BORDURE),
        ('ALIGN',       (1,0), (1,-1), 'CENTER'),
    ]))
    elems.append(gt)
    elems.append(Spacer(1, 0.4*cm))

    # QR CODE + MENTION LÉGALE
    qr_rl   = RLImage(qr_buffer, width=3.5*cm, height=3.5*cm)
    mention = Paragraph(
        f'Ce document certifie que le véhicule <b>{vehicule.immatriculation}</b> '
        f'({vehicule.marque} {vehicule.modele}) est couvert par <b>ASSURANCY</b> '
        f'du <b>{contrat.date_debut}</b> au <b>{contrat.date_fin}</b>.<br/><br/>'
        'Ce contrat est nul et sans effet en cas de non-respect des clauses. '
        'Authentifiez ce document en scannant le QR Code.',
        s_mention
    )
    bt = Table([[qr_rl, mention]], colWidths=[4.5*cm, 13.5*cm])
    bt.setStyle(TableStyle([
        ('BACKGROUND', (0,0),(-1,-1), GRIS_FOND),
        ('ROWPADDING', (0,0),(-1,-1), 12),
        ('VALIGN',     (0,0),(-1,-1), 'MIDDLE'),
        ('BOX',        (0,0),(-1,-1), 0.5, BORDURE),
    ]))
    elems.append(bt)
    elems.append(Spacer(1, 0.3*cm))

    # FOOTER
    ft = Table([[Paragraph(
        f'ASSURANCY — Plateforme d\'assurance automobile — Mauritanie | Réf: {contrat.numero_contrat} | Émis le {date.today()}',
        s_footer
    )]], colWidths=[W])
    ft.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,-1),BLEU), ('ROWPADDING',(0,0),(-1,-1),8)]))
    elems.append(ft)

    doc.build(elems)
    buffer.seek(0)

    response = HttpResponse(buffer, content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="attestation_{contrat.numero_contrat}.pdf"'
    response['Access-Control-Allow-Origin'] = '*'
    return response


# ── PAIEMENTS ─────────────────────────────────────────────────────────────────

@api_view(['GET', 'POST'])
def paiements(request):
    user, err = get_user_from_token(request)
    if err:
        return err
    if request.method == 'GET':
        qs = Paiement.objects.filter(utilisateur=user).order_by('-date_paiement')
        return Response({'success': True, 'paiements': PaiementSerializer(qs, many=True).data})

    serializer = PaiementCreateSerializer(data=request.data)
    if not serializer.is_valid():
        return Response({'success': False, 'errors': serializer.errors}, status=400)
    data = serializer.validated_data
    try:
        contrat = Contrat.objects.get(id=data['contrat_id'], utilisateur=user)
    except Contrat.DoesNotExist:
        return Response({'success': False, 'message': 'Contrat non trouve.'}, status=404)
    reference = 'PAY-' + str(uuid.uuid4()).replace('-', '').upper()[:12]
    paiement  = Paiement.objects.create(
        contrat     = contrat,
        utilisateur = user,
        montant     = data['montant'],
        methode     = data['methode'],
        reference   = reference,
        notes       = data.get('notes', ''),
        statut      = 'EN_ATTENTE',
    )
    return Response({'success': True, 'message': 'Paiement initie.', 'paiement': PaiementSerializer(paiement).data}, status=201)


@api_view(['GET'])
def paiement_detail(request, paiement_id):
    user, err = get_user_from_token(request)
    if err:
        return err
    try:
        paiement = Paiement.objects.get(id=paiement_id, utilisateur=user)
    except Paiement.DoesNotExist:
        return Response({'success': False, 'message': 'Paiement non trouve.'}, status=404)
    return Response({'success': True, 'paiement': PaiementSerializer(paiement).data})


# ── PAIEMENT MOBILE ───────────────────────────────────────────────────────────

@api_view(['POST'])
def paiement_mobile(request):
    user, err = get_user_from_token(request)
    if err:
        return err

    serializer = PaiementMobileSerializer(data=request.data)
    if not serializer.is_valid():
        return Response({'success': False, 'errors': serializer.errors}, status=400)

    data = serializer.validated_data

    try:
        contrat = Contrat.objects.get(id=data['contrat_id'], utilisateur=user)
    except Contrat.DoesNotExist:
        return Response({'success': False, 'message': 'Contrat non trouve.'}, status=404)

    if contrat.statut == 'ACTIF':
        return Response({'success': False, 'message': 'Ce contrat est deja actif.'}, status=400)

    if float(data['montant']) != float(contrat.prime_montant):
        return Response({
            'success': False,
            'message': f'Montant incorrect. Prime attendue : {contrat.prime_montant} MRU.'
        }, status=400)

    app_prefix = {
        'bankily': 'BNK', 'masrvi': 'MSR', 'sedad': 'SDD',
        'bimbank': 'BIM', 'rasdi':  'RSD', 'click':  'CLK',
    }
    prefix    = app_prefix.get(data['app_paiement'], 'PAY')
    reference = f"{prefix}-{str(uuid.uuid4()).replace('-', '').upper()[:10]}"
    methode   = APP_METHODE_MAP.get(data['app_paiement'].lower(), 'MASRVI')

    paiement = Paiement.objects.create(
        contrat           = contrat,
        utilisateur       = user,
        montant           = data['montant'],
        methode           = methode,
        reference         = reference,
        statut            = 'CONFIRME',
        date_confirmation = timezone.now(),
        notes             = (
            f"Paiement via {data['app_paiement'].capitalize()} "
            f"— Tel: {data['telephone']}"
            + (f" — {data['notes']}" if data.get('notes') else '')
        ),
    )

    contrat.statut = 'ACTIF'
    qr_data = (
        f"ASSURANCY|{contrat.numero_contrat}"
        f"|{contrat.vehicule.immatriculation}"
        f"|{contrat.type_assurance}"
        f"|{contrat.date_debut}|{contrat.date_fin}|ACTIF"
    )
    contrat.qr_code_data = qr_data
    contrat.save()

    creer_notification(
        utilisateur = user,
        titre       = 'Paiement confirme',
        message     = (
            f"Votre paiement de {data['montant']} MRU pour le contrat "
            f"{contrat.numero_contrat} via {data['app_paiement'].capitalize()} "
            f"a ete confirme. Reference : {reference}"
        ),
        type_notif  = 'PAIEMENT',
        lien        = f'/contrats/{contrat.id}/',
    )

    return Response({
        'success': True,
        'message': f'Paiement confirme via {data["app_paiement"].capitalize()} !',
        'data': {
            'paiement':        PaiementSerializer(paiement).data,
            'contrat':         ContratSerializer(contrat).data,
            'reference':       reference,
            'qr_code_data':    qr_data,
            'attestation_url': f'/api/contrats/{contrat.id}/attestation/',
        }
    }, status=201)


# ── RENOUVELLEMENT ────────────────────────────────────────────────────────────

@api_view(['POST'])
def renouveler_contrat(request, contrat_id):
    user, err = get_user_from_token(request)
    if err:
        return err

    try:
        contrat_ancien = Contrat.objects.get(id=contrat_id, utilisateur=user)
    except Contrat.DoesNotExist:
        return Response({'success': False, 'message': 'Contrat non trouve.'}, status=404)

    app_paiement = request.data.get('app_paiement')
    telephone    = request.data.get('telephone', '')

    if not app_paiement:
        return Response({'success': False, 'message': 'app_paiement requis.'}, status=400)

    nouvelle_debut = contrat_ancien.date_fin
    duree          = contrat_ancien.duree_mois
    nouvelle_fin   = nouvelle_debut.replace(
        month=((nouvelle_debut.month - 1 + duree) % 12) + 1,
        year=nouvelle_debut.year + (nouvelle_debut.month - 1 + duree) // 12
    )

    nouveau_contrat = Contrat.objects.create(
        numero_contrat = '',
        utilisateur    = user,
        vehicule       = contrat_ancien.vehicule,
        type_assurance = contrat_ancien.type_assurance,
        duree_mois     = contrat_ancien.duree_mois,
        prime_montant  = contrat_ancien.prime_montant,
        date_debut     = nouvelle_debut,
        date_fin       = nouvelle_fin,
        statut         = 'ACTIF',
    )

    methode   = APP_METHODE_MAP.get(app_paiement.lower(), 'MASRVI')
    prefix    = app_paiement[:3].upper()
    reference = f"RNW-{prefix}-{str(uuid.uuid4()).replace('-', '').upper()[:8]}"

    paiement = Paiement.objects.create(
        contrat           = nouveau_contrat,
        utilisateur       = user,
        montant           = contrat_ancien.prime_montant,
        methode           = methode,
        reference         = reference,
        statut            = 'CONFIRME',
        date_confirmation = timezone.now(),
        notes             = f"Renouvellement via {app_paiement} — Tel: {telephone}",
    )

    creer_notification(
        utilisateur = user,
        titre       = 'Contrat renouvele',
        message     = (
            f"Votre contrat {contrat_ancien.numero_contrat} a ete renouvele "
            f"jusqu'au {nouvelle_fin}. Nouveau paiement : {reference}"
        ),
        type_notif  = 'CONTRAT',
    )

    return Response({
        'success': True,
        'message': 'Contrat renouvele avec succes !',
        'data': {
            'nouveau_contrat': ContratSerializer(nouveau_contrat).data,
            'paiement':        PaiementSerializer(paiement).data,
        }
    }, status=201)


# ── SINISTRES ─────────────────────────────────────────────────────────────────

@api_view(['GET', 'POST'])
def sinistres(request):
    user, err = get_user_from_token(request)
    if err:
        return err
    if request.method == 'GET':
        qs = Sinistre.objects.filter(utilisateur=user).order_by('-date_declaration')
        return Response({'success': True, 'sinistres': SinistreSerializer(qs, many=True).data})
    serializer = SinistreCreateSerializer(data=request.data)
    if not serializer.is_valid():
        return Response({'success': False, 'errors': serializer.errors}, status=400)
    data = serializer.validated_data
    try:
        contrat = Contrat.objects.get(id=data['contrat_id'], utilisateur=user)
    except Contrat.DoesNotExist:
        return Response({'success': False, 'message': 'Contrat non trouve.'}, status=404)
    if contrat.statut != 'ACTIF':
        return Response({'success': False, 'message': 'Le contrat doit etre ACTIF pour declarer un sinistre.'}, status=400)
    sinistre = Sinistre.objects.create(
        numero_sinistre = '',
        contrat         = contrat,
        utilisateur     = user,
        description     = data['description'],
        lieu_accident   = data.get('lieu_accident', ''),
        latitude        = data.get('latitude'),
        longitude       = data.get('longitude'),
        date_accident   = data['date_accident'],
        statut          = 'DECLARE',
    )
    return Response({'success': True, 'message': 'Sinistre declare.', 'sinistre': SinistreSerializer(sinistre).data}, status=201)


@api_view(['GET', 'PUT'])
def sinistre_detail(request, sinistre_id):
    user, err = get_user_from_token(request)
    if err:
        return err
    try:
        sinistre = Sinistre.objects.get(id=sinistre_id, utilisateur=user)
    except Sinistre.DoesNotExist:
        return Response({'success': False, 'message': 'Sinistre non trouve.'}, status=404)
    if request.method == 'GET':
        return Response({'success': True, 'sinistre': SinistreSerializer(sinistre).data})
    for field in ['description', 'lieu_accident', 'latitude', 'longitude']:
        if field in request.data:
            setattr(sinistre, field, request.data[field])
    sinistre.save()
    return Response({'success': True, 'message': 'Sinistre mis a jour.', 'sinistre': SinistreSerializer(sinistre).data})


# ── DOCUMENTS ─────────────────────────────────────────────────────────────────

@api_view(['GET', 'POST'])
def documents(request):
    user, err = get_user_from_token(request)
    if err:
        return err
    if request.method == 'GET':
        qs = Document.objects.filter(utilisateur=user)
        if request.GET.get('contrat_id'):  qs = qs.filter(contrat_id=request.GET['contrat_id'])
        if request.GET.get('vehicule_id'): qs = qs.filter(vehicule_id=request.GET['vehicule_id'])
        if request.GET.get('sinistre_id'): qs = qs.filter(sinistre_id=request.GET['sinistre_id'])
        return Response({'success': True, 'documents': DocumentSerializer(qs, many=True).data})
    type_document = request.data.get('type_document')
    nom_fichier   = request.data.get('nom_fichier')
    url_fichier   = request.data.get('url_fichier', '')
    if not type_document or not nom_fichier:
        return Response({'success': False, 'message': 'type_document et nom_fichier requis.'}, status=400)
    doc = Document.objects.create(
        utilisateur   = user,
        contrat_id    = request.data.get('contrat_id'),
        vehicule_id   = request.data.get('vehicule_id'),
        sinistre_id   = request.data.get('sinistre_id'),
        type_document = type_document,
        nom_fichier   = nom_fichier,
        url_fichier   = url_fichier or f'/media/docs/{nom_fichier}',
        taille_ko     = request.data.get('taille_ko'),
        statut        = 'VALIDE',
    )
    return Response({'success': True, 'document': DocumentSerializer(doc).data}, status=201)


@api_view(['POST'])
def documents_upload(request):
    user, err = get_user_from_token(request)
    if err:
        return err
    fichier       = request.FILES.get('fichier')
    type_document = request.data.get('type_document', 'AUTRE')
    if not fichier:
        return Response({'success': False, 'message': 'Fichier manquant.'}, status=400)
    chemin = f'documents/user_{user.id}/{type_document.lower()}_{fichier.name}'
    saved  = default_storage.save(chemin, ContentFile(fichier.read()))
    url    = default_storage.url(saved)
    doc = Document.objects.create(
        utilisateur   = user,
        vehicule_id   = request.data.get('vehicule_id'),
        contrat_id    = request.data.get('contrat_id'),
        sinistre_id   = request.data.get('sinistre_id'),
        type_document = type_document,
        nom_fichier   = fichier.name,
        url_fichier   = url,
        taille_ko     = fichier.size // 1024,
        statut        = 'VALIDE',
    )
    return Response({'success': True, 'message': 'Document uploade.', 'document': DocumentSerializer(doc).data, 'url': url}, status=201)


@api_view(['GET', 'DELETE'])
def document_detail(request, document_id):
    user, err = get_user_from_token(request)
    if err:
        return err
    try:
        doc = Document.objects.get(id=document_id, utilisateur=user)
    except Document.DoesNotExist:
        return Response({'success': False, 'message': 'Document non trouve.'}, status=404)
    if request.method == 'GET':
        return Response({'success': True, 'document': DocumentSerializer(doc).data})
    doc.statut = 'REJETE'
    doc.save()
    return Response({'success': True, 'message': 'Document supprime.'})


# ── NOTIFICATIONS ─────────────────────────────────────────────────────────────

@api_view(['GET'])
def notifications(request):
    user, err = get_user_from_token(request)
    if err:
        return err
    qs = Notification.objects.filter(utilisateur=user).order_by('-date_envoi')
    return Response({'success': True, 'notifications': NotificationSerializer(qs, many=True).data})


@api_view(['PUT'])
def marquer_notification_lue(request, notif_id):
    user, err = get_user_from_token(request)
    if err:
        return err
    try:
        notif = Notification.objects.get(id=notif_id, utilisateur=user)
    except Notification.DoesNotExist:
        return Response({'success': False, 'message': 'Notification non trouvee.'}, status=404)
    notif.lu           = 1
    notif.date_lecture = timezone.now()
    notif.save()
    return Response({'success': True, 'message': 'Notification marquee comme lue.'})

# ══════════════════════════════════════════════════════
# HELPER ADMIN — vérifier que l'utilisateur est ADMIN
# ══════════════════════════════════════════════════════
def get_admin_from_token(request):
    user, err = get_user_from_token(request)
    if err:
        return None, err
    if user.role != 'ADMIN':
        return None, Response({'success': False, 'message': 'Accès réservé aux administrateurs.'}, status=403)
    return user, None


# ══════════════════════════════════════════════════════
# ADMIN — TABLEAU DE BORD (statistiques réelles)
# GET /admin/dashboard/
# ══════════════════════════════════════════════════════
@api_view(['GET'])
def admin_dashboard(request):
    admin, err = get_admin_from_token(request)
    if err:
        return err

    today      = date.today()
    debut_mois = today.replace(day=1)

    # KPIs
    total_contrats    = Contrat.objects.count()
    contrats_actifs   = Contrat.objects.filter(statut='ACTIF').count()
    contrats_attente  = Contrat.objects.filter(statut='EN_ATTENTE').count()
    contrats_expires  = Contrat.objects.filter(statut='EXPIRE').count()
    total_clients     = Utilisateur.objects.filter(role='CLIENT', statut='ACTIF').count()
    total_agents      = Utilisateur.objects.filter(role='AGENT').count()
    total_experts     = Utilisateur.objects.filter(role='EXPERT').count()
    sinistres_cours   = Sinistre.objects.filter(statut__in=['DECLARE', 'EN_COURS']).count()
    sinistres_total   = Sinistre.objects.count()

    # Primes collectées
    from django.db.models import Sum, Count
    primes = Paiement.objects.filter(statut='CONFIRME').aggregate(total=Sum('montant'))
    primes_total = float(primes['total'] or 0)
    primes_mois  = float(Paiement.objects.filter(statut='CONFIRME', date_paiement__gte=debut_mois).aggregate(total=Sum('montant'))['total'] or 0)

    # Contrats ce mois
    contrats_mois = Contrat.objects.filter(date_souscription__gte=debut_mois).count()

    # Évolution 6 derniers mois
    from dateutil.relativedelta import relativedelta
    evolution = []
    for i in range(5, -1, -1):
        d     = today - relativedelta(months=i)
        debut = d.replace(day=1)
        fin   = (debut + relativedelta(months=1))
        nb    = Contrat.objects.filter(date_souscription__gte=debut, date_souscription__lt=fin).count()
        evolution.append({'mois': debut.strftime('%b %Y'), 'contrats': nb})

    # Alertes
    alertes = []
    expiration_7j = Contrat.objects.filter(statut='ACTIF', date_fin__lte=today + timedelta(days=7)).count()
    if expiration_7j > 0:
        alertes.append({'type': 'WARNING', 'msg': f'{expiration_7j} contrat(s) expirent dans 7 jours'})
    sinistres_48h = Sinistre.objects.filter(statut='DECLARE', date_declaration__lte=timezone.now() - timedelta(hours=48)).count()
    if sinistres_48h > 0:
        alertes.append({'type': 'DANGER', 'msg': f'{sinistres_48h} sinistre(s) sans réponse (+48h)'})
    paiements_attente = Paiement.objects.filter(statut='EN_ATTENTE').count()
    if paiements_attente > 0:
        alertes.append({'type': 'INFO', 'msg': f'{paiements_attente} paiement(s) en attente'})
    nouveaux = Utilisateur.objects.filter(date_creation__gte=debut_mois).count()
    if nouveaux > 0:
        alertes.append({'type': 'SUCCESS', 'msg': f'{nouveaux} nouveau(x) inscrit(s) ce mois'})

    # Répartition type assurance
    tous_risques = Contrat.objects.filter(type_assurance='TOUS_RISQUES').count()
    tiers        = Contrat.objects.filter(type_assurance='TIERS').count()
    total_c      = tous_risques + tiers or 1

    # Répartition durée
    d3  = Contrat.objects.filter(duree_mois=3).count()
    d6  = Contrat.objects.filter(duree_mois=6).count()
    d12 = Contrat.objects.filter(duree_mois=12).count()
    total_d = d3 + d6 + d12 or 1

    # Derniers contrats
    derniers = Contrat.objects.select_related('utilisateur', 'vehicule').order_by('-date_souscription')[:5]
    derniers_data = []
    for c in derniers:
        derniers_data.append({
            'numero':     c.numero_contrat,
            'client':     f'{c.utilisateur.prenom} {c.utilisateur.nom}',
            'telephone':  c.utilisateur.telephone,
            'type':       c.type_assurance,
            'prime':      float(c.prime_montant),
            'statut':     c.statut,
            'date':       str(c.date_souscription)[:10] if c.date_souscription else '',
            'vehicule':   f'{c.vehicule.marque} {c.vehicule.modele}',
            'immat':      c.vehicule.immatriculation,
        })

    return Response({
        'success': True,
        'kpis': {
            'contrats_actifs':  contrats_actifs,
            'contrats_attente': contrats_attente,
            'contrats_expires': contrats_expires,
            'total_contrats':   total_contrats,
            'contrats_mois':    contrats_mois,
            'total_clients':    total_clients,
            'total_agents':     total_agents,
            'total_experts':    total_experts,
            'sinistres_cours':  sinistres_cours,
            'sinistres_total':  sinistres_total,
            'primes_total':     primes_total,
            'primes_mois':      primes_mois,
        },
        'evolution':   evolution,
        'alertes':     alertes,
        'derniers_contrats': derniers_data,
        'repartition': {
            'tous_risques_pct': round(tous_risques / total_c * 100),
            'tiers_pct':        round(tiers / total_c * 100),
            'd3_pct':           round(d3 / total_d * 100),
            'd6_pct':           round(d6 / total_d * 100),
            'd12_pct':          round(d12 / total_d * 100),
        },
    })


# ══════════════════════════════════════════════════════
# ADMIN — GESTION UTILISATEURS
# GET/POST /admin/utilisateurs/
# PUT/DELETE /admin/utilisateurs/<id>/
# ══════════════════════════════════════════════════════
@api_view(['GET', 'POST'])
def admin_utilisateurs(request):
    admin, err = get_admin_from_token(request)
    if err:
        return err

    if request.method == 'GET':
        role   = request.GET.get('role')
        statut = request.GET.get('statut')
        search = request.GET.get('search', '')
        qs     = Utilisateur.objects.all().order_by('-date_creation')
        if role:   qs = qs.filter(role=role)
        if statut: qs = qs.filter(statut=statut)
        if search: qs = qs.filter(
            nom__icontains=search
        ) | qs.filter(prenom__icontains=search) | qs.filter(telephone__icontains=search)
        return Response({'success': True, 'utilisateurs': UtilisateurSerializer(qs, many=True).data, 'total': qs.count()})

    # POST — créer un utilisateur
    nom       = request.data.get('nom', '')
    prenom    = request.data.get('prenom', '')
    telephone = request.data.get('telephone', '')
    role      = request.data.get('role', 'CLIENT')
    code_pin  = request.data.get('code_pin', '0000')
    email     = request.data.get('email', '')
    nni       = request.data.get('nni', '')

    if not nom or not prenom or not telephone:
        return Response({'success': False, 'message': 'Nom, prénom et téléphone obligatoires.'}, status=400)
    try:
        user = Utilisateur.objects.create(
            nom=nom, prenom=prenom, telephone=telephone,
            role=role, email=email, nni=nni,
            code_pin=make_password(code_pin),
            statut='ACTIF', otp_verifie=1,
        )
        return Response({'success': True, 'message': 'Utilisateur créé.', 'utilisateur': UtilisateurSerializer(user).data}, status=201)
    except IntegrityError:
        return Response({'success': False, 'message': 'Téléphone ou NNI déjà utilisé.'}, status=400)


@api_view(['GET', 'PUT', 'DELETE'])
def admin_utilisateur_detail(request, user_id):
    admin, err = get_admin_from_token(request)
    if err:
        return err
    try:
        user = Utilisateur.objects.get(id=user_id)
    except Utilisateur.DoesNotExist:
        return Response({'success': False, 'message': 'Utilisateur non trouvé.'}, status=404)

    if request.method == 'GET':
        contrats_user = Contrat.objects.filter(utilisateur=user).count()
        return Response({'success': True, 'utilisateur': UtilisateurSerializer(user).data, 'nb_contrats': contrats_user})

    if request.method == 'PUT':
        for field in ['nom', 'prenom', 'email', 'telephone', 'nni', 'adresse', 'role', 'statut']:
            if field in request.data:
                setattr(user, field, request.data[field])
        if 'code_pin' in request.data and request.data['code_pin']:
            user.code_pin = make_password(request.data['code_pin'])
        user.save()
        return Response({'success': True, 'message': 'Utilisateur mis à jour.', 'utilisateur': UtilisateurSerializer(user).data})

    # DELETE → désactiver
    user.statut = 'SUSPENDU'
    user.save()
    return Response({'success': True, 'message': 'Utilisateur suspendu.'})


# ══════════════════════════════════════════════════════
# ADMIN — GESTION CONTRATS
# GET /admin/contrats/
# PUT /admin/contrats/<id>/
# ══════════════════════════════════════════════════════
@api_view(['GET'])
def admin_contrats(request):
    admin, err = get_admin_from_token(request)
    if err:
        return err

    statut = request.GET.get('statut')
    type_a = request.GET.get('type_assurance')
    search = request.GET.get('search', '')
    qs     = Contrat.objects.select_related('utilisateur', 'vehicule').order_by('-date_souscription')
    if statut: qs = qs.filter(statut=statut)
    if type_a: qs = qs.filter(type_assurance=type_a)
    if search: qs = qs.filter(numero_contrat__icontains=search) | qs.filter(vehicule__immatriculation__icontains=search)

    data = []
    for c in qs:
        data.append({
            'id':           c.id,
            'numero':       c.numero_contrat,
            'client':       f'{c.utilisateur.prenom} {c.utilisateur.nom}',
            'telephone':    c.utilisateur.telephone,
            'type':         c.type_assurance,
            'duree':        c.duree_mois,
            'prime':        float(c.prime_montant),
            'statut':       c.statut,
            'date_debut':   str(c.date_debut),
            'date_fin':     str(c.date_fin),
            'vehicule':     f'{c.vehicule.marque} {c.vehicule.modele}',
            'immat':        c.vehicule.immatriculation,
        })
    return Response({'success': True, 'contrats': data, 'total': qs.count()})


@api_view(['GET', 'PUT'])
def admin_contrat_detail(request, contrat_id):
    admin, err = get_admin_from_token(request)
    if err:
        return err
    try:
        contrat = Contrat.objects.get(id=contrat_id)
    except Contrat.DoesNotExist:
        return Response({'success': False, 'message': 'Contrat non trouvé.'}, status=404)
    if request.method == 'GET':
        return Response({'success': True, 'contrat': ContratSerializer(contrat).data})
    for field in ['statut']:
        if field in request.data:
            setattr(contrat, field, request.data[field])
    contrat.save()
    return Response({'success': True, 'message': 'Contrat mis à jour.', 'contrat': ContratSerializer(contrat).data})


# ══════════════════════════════════════════════════════
# ADMIN — GESTION SINISTRES
# GET /admin/sinistres/
# PUT /admin/sinistres/<id>/
# ══════════════════════════════════════════════════════
@api_view(['GET'])
def admin_sinistres(request):
    admin, err = get_admin_from_token(request)
    if err:
        return err

    statut = request.GET.get('statut')
    qs     = Sinistre.objects.select_related('utilisateur', 'contrat').order_by('-date_declaration')
    if statut: qs = qs.filter(statut=statut)

    data = []
    for s in qs:
        data.append({
            'id':            s.id,
            'numero':        s.numero_sinistre,
            'client':        f'{s.utilisateur.prenom} {s.utilisateur.nom}',
            'telephone':     s.utilisateur.telephone,
            'description':   s.description,
            'lieu':          s.lieu_accident,
            'date_accident': str(s.date_accident)[:10] if s.date_accident else '',
            'date_decl':     str(s.date_declaration)[:10] if s.date_declaration else '',
            'statut':        s.statut,
            'contrat':       s.contrat.numero_contrat,
        })
    return Response({'success': True, 'sinistres': data, 'total': qs.count()})


@api_view(['PUT'])
def admin_sinistre_detail(request, sinistre_id):
    admin, err = get_admin_from_token(request)
    if err:
        return err
    try:
        sinistre = Sinistre.objects.get(id=sinistre_id)
    except Sinistre.DoesNotExist:
        return Response({'success': False, 'message': 'Sinistre non trouvé.'}, status=404)
    nouveau_statut = request.data.get('statut')
    if nouveau_statut and nouveau_statut in ['DECLARE', 'EN_COURS', 'EXPERTISE', 'APPROUVE', 'REJETE', 'CLOTURE', 'INDEMNISE']:
        sinistre.statut = nouveau_statut
        sinistre.save()
        # Notifier le client
        creer_notification(
            utilisateur=sinistre.utilisateur,
            titre='Mise à jour sinistre',
            message=f'Votre sinistre {sinistre.numero_sinistre} est maintenant : {nouveau_statut}',
            type_notif='SINISTRE',
        )
    return Response({'success': True, 'message': 'Sinistre mis à jour.', 'sinistre': SinistreSerializer(sinistre).data})


# ══════════════════════════════════════════════════════
# ADMIN — NOTIFICATIONS (envoi groupé)
# POST /admin/notifications/envoyer/
# GET  /admin/notifications/historique/
# ══════════════════════════════════════════════════════
@api_view(['POST'])
def admin_envoyer_notification(request):
    admin, err = get_admin_from_token(request)
    if err:
        return err

    titre        = request.data.get('titre', '')
    message      = request.data.get('message', '')
    destinataires = request.data.get('destinataires', 'TOUS')  # TOUS, CLIENT, AGENT, EXPERT

    if not titre or not message:
        return Response({'success': False, 'message': 'Titre et message requis.'}, status=400)

    if destinataires == 'TOUS':
        users = Utilisateur.objects.filter(statut='ACTIF')
    else:
        users = Utilisateur.objects.filter(statut='ACTIF', role=destinataires)

    nb = 0
    for user in users:
        creer_notification(user, titre, message, type_notif='INFO')
        nb += 1

    return Response({'success': True, 'message': f'Notification envoyée à {nb} utilisateur(s).', 'nb_destinataires': nb})


@api_view(['GET'])
def admin_notifications_historique(request):
    admin, err = get_admin_from_token(request)
    if err:
        return err
    # Récupérer les notifications distinctes par titre (dernières)
    from django.db.models import Max
    notifs = Notification.objects.values('titre', 'message', 'type_notif').annotate(
        nb=Count('id'), derniere=Max('date_envoi')
    ).order_by('-derniere')[:20]
    return Response({'success': True, 'historique': list(notifs)})


# ══════════════════════════════════════════════════════
# ADMIN — EXPORT CSV
# GET /admin/export/<type>/
# ══════════════════════════════════════════════════════
@api_view(['GET'])
def admin_export(request, type_export):
    admin, err = get_admin_from_token(request)
    if err:
        return err

    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{type_export}_{date.today()}.csv"'
    response['Access-Control-Allow-Origin'] = '*'
    response.write('\ufeff')  # BOM UTF-8 pour Excel
    writer = csv.writer(response)

    import csv

    if type_export == 'utilisateurs':
        writer.writerow(['ID', 'Nom', 'Prénom', 'Téléphone', 'Email', 'NNI', 'Rôle', 'Statut', 'Date création'])
        for u in Utilisateur.objects.all().order_by('-date_creation'):
            writer.writerow([u.id, u.nom, u.prenom, u.telephone, u.email, u.nni, u.role, u.statut, str(u.date_creation)[:10]])

    elif type_export == 'contrats':
        writer.writerow(['N° Contrat', 'Client', 'Téléphone', 'Véhicule', 'Immatriculation',
                         'Type', 'Durée', 'Prime (MRU)', 'Statut', 'Date début', 'Date fin'])
        for c in Contrat.objects.select_related('utilisateur', 'vehicule').order_by('-date_souscription'):
            writer.writerow([
                c.numero_contrat,
                f'{c.utilisateur.prenom} {c.utilisateur.nom}',
                c.utilisateur.telephone,
                f'{c.vehicule.marque} {c.vehicule.modele}',
                c.vehicule.immatriculation,
                c.type_assurance, c.duree_mois,
                float(c.prime_montant), c.statut,
                str(c.date_debut), str(c.date_fin),
            ])

    elif type_export == 'paiements':
        writer.writerow(['Référence', 'Contrat', 'Client', 'Montant (MRU)', 'Méthode', 'Statut', 'Date'])
        for p in Paiement.objects.select_related('contrat', 'utilisateur').order_by('-date_paiement'):
            writer.writerow([
                p.reference, p.contrat.numero_contrat,
                f'{p.utilisateur.prenom} {p.utilisateur.nom}',
                float(p.montant), p.methode, p.statut,
                str(p.date_paiement)[:10] if p.date_paiement else '',
            ])

    elif type_export == 'sinistres':
        writer.writerow(['N° Sinistre', 'Contrat', 'Client', 'Description', 'Lieu', 'Date accident', 'Statut'])
        for s in Sinistre.objects.select_related('utilisateur', 'contrat').order_by('-date_declaration'):
            writer.writerow([
                s.numero_sinistre, s.contrat.numero_contrat,
                f'{s.utilisateur.prenom} {s.utilisateur.nom}',
                s.description, s.lieu_accident,
                str(s.date_accident)[:10] if s.date_accident else '',
                s.statut,
            ])

    elif type_export == 'vehicules':
        writer.writerow(['ID', 'Marque', 'Modèle', 'Année', 'Immatriculation', 'Châssis',
                         'Énergie', 'Puissance CV', 'Nb Places', 'Propriétaire', 'Téléphone', 'Statut'])
        for v in Vehicule.objects.select_related('utilisateur').order_by('-id'):
            writer.writerow([
                v.id, v.marque, v.modele, v.annee,
                v.immatriculation, v.numero_chassis, v.energie,
                getattr(v, 'puissance_cv', ''),
                getattr(v, 'nombre_places', ''),
                f'{v.utilisateur.prenom} {v.utilisateur.nom}',
                v.utilisateur.telephone, v.statut,
            ])
    else:
        return Response({'success': False, 'message': 'Type export inconnu.'}, status=400)

    return response


# ══════════════════════════════════════════════════════
# ADMIN — CONFIGURATION TARIFS
# GET/PUT /admin/tarifs/
# ══════════════════════════════════════════════════════
@api_view(['GET', 'PUT'])
def admin_tarifs(request):
    admin, err = get_admin_from_token(request)
    if err:
        return err

    # Tarifs stockés dans settings (ou une table de config)
    # Pour l'instant on retourne/reçoit les valeurs du barème
    if request.method == 'GET':
        return Response({
            'success': True,
            'tarifs': {
                'cv': {'7':  8000, '10': 12000, '15': 18000, '16': 25000},
                'places': {'5': 0, '9': 2000, '10': 5000},
                'coef_type': {'TIERS': 1.0, 'TOUS_RISQUES': 2.5},
                'coef_duree': {'3': 0.30, '6': 0.55, '12': 1.00},
            }
        })

    # PUT — mise à jour (à connecter à une table de config)
    return Response({'success': True, 'message': 'Tarifs mis à jour. (Redémarrer le serveur pour appliquer)'})# â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
# VUES ADMIN â€” Ã€ AJOUTER Ã€ LA FIN DE views.py
# â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•

def require_admin(request):
    """VÃ©rifie que l'utilisateur est ADMIN ou AGENT."""
    user, err = get_user_from_token(request)
    if err:
        return None, err
    if user.role not in ['ADMIN', 'AGENT']:
        return None, Response({'success': False, 'message': 'AccÃ¨s refusÃ©.'}, status=403)
    return user, None


# â”€â”€ ADMIN : TABLEAU DE BORD â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@api_view(['GET'])
def admin_dashboard(request):
    user, err = require_admin(request)
    if err:
        return err

    from django.db.models import Sum, Count
    from django.utils import timezone

    total_utilisateurs  = Utilisateur.objects.count()
    clients_actifs      = Utilisateur.objects.filter(role='CLIENT', statut='ACTIF').count()
    contrats_actifs     = Contrat.objects.filter(statut='ACTIF').count()
    contrats_en_attente = Contrat.objects.filter(statut='EN_ATTENTE').count()
    sinistres_declares  = Sinistre.objects.filter(statut='DECLARE').count()
    sinistres_en_cours  = Sinistre.objects.filter(statut='EN_COURS').count()

    primes = Contrat.objects.filter(statut='ACTIF').aggregate(total=Sum('prime_montant'))
    total_primes = float(primes['total'] or 0)

    # Contrats expirant dans 7 jours
    dans_7j = timezone.now().date() + timedelta(days=7)
    expirent_bientot = Contrat.objects.filter(
        statut='ACTIF',
        date_fin__lte=dans_7j,
        date_fin__gte=timezone.now().date()
    ).count()

    # Paiements en attente
    paiements_attente = Paiement.objects.filter(statut='EN_ATTENTE').count()

    return Response({'success': True, 'kpis': {
            'total_utilisateurs':  total_utilisateurs,
            'clients_actifs':      clients_actifs,
            'contrats_actifs':     contrats_actifs,
            'contrats_en_attente': contrats_en_attente,
            'sinistres_declares':  sinistres_declares,
            'sinistres_en_cours':  sinistres_en_cours,
            'total_primes':        total_primes,
            'expirent_bientot':    expirent_bientot,
            'paiements_attente':   paiements_attente,
        }
    })


# â”€â”€ ADMIN : UTILISATEURS â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@api_view(['GET', 'POST'])
def admin_utilisateurs(request):
    user, err = require_admin(request)
    if err:
        return err

    if request.method == 'GET':
        qs = Utilisateur.objects.all().order_by('-date_creation')

        role   = request.GET.get('role')
        statut = request.GET.get('statut')
        search = request.GET.get('search')

        if role and role != 'TOUS':
            qs = qs.filter(role=role)
        if statut:
            qs = qs.filter(statut=statut)
        if search:
            from django.db.models import Q
            qs = qs.filter(
                Q(nom__icontains=search) |
                Q(prenom__icontains=search) |
                Q(telephone__icontains=search) |
                Q(email__icontains=search)
            )

        data = [{
            'id':         u.id,
            'nom':        u.nom,
            'prenom':     u.prenom,
            'telephone':  u.telephone,
            'email':      u.email or '',
            'nni':        u.nni or '',
            'role':       u.role,
            'statut':     u.statut,
            'date_creation': str(u.date_creation)[:10],
        } for u in qs]

        return Response({'success': True, 'utilisateurs': data, 'total': len(data)})

    # POST â€” CrÃ©er un utilisateur
    from django.contrib.auth.hashers import make_password
    data = request.data
    try:
        u = Utilisateur.objects.create(
            nom       = data.get('nom', ''),
            prenom    = data.get('prenom', ''),
            telephone = data.get('telephone', ''),
            email     = data.get('email', ''),
            nni       = data.get('nni', ''),
            role      = data.get('role', 'CLIENT'),
            statut    = 'ACTIF',
            code_pin  = make_password(data.get('code_pin', '0000')),
            otp_verifie = 1,
        )
        return Response({'success': True, 'message': 'Utilisateur crÃ©Ã©.', 'id': u.id}, status=201)
    except Exception as e:
        return Response({'success': False, 'message': str(e)}, status=400)


@api_view(['GET', 'PUT', 'DELETE'])
def admin_utilisateur_detail(request, user_id):
    user, err = require_admin(request)
    if err:
        return err

    try:
        u = Utilisateur.objects.get(id=user_id)
    except Utilisateur.DoesNotExist:
        return Response({'success': False, 'message': 'Utilisateur non trouvÃ©.'}, status=404)

    if request.method == 'GET':
        return Response({'success': True, 'utilisateur': {
            'id': u.id, 'nom': u.nom, 'prenom': u.prenom,
            'telephone': u.telephone, 'email': u.email or '',
            'nni': u.nni or '', 'adresse': u.adresse or '',
            'role': u.role, 'statut': u.statut,
        }})

    if request.method == 'PUT':
        for field in ['nom', 'prenom', 'email', 'nni', 'adresse', 'role', 'statut']:
            if field in request.data:
                setattr(u, field, request.data[field])
        u.save()
        return Response({'success': True, 'message': 'Utilisateur mis Ã  jour.'})

    # DELETE â€” Suspendre
    u.statut = 'SUSPENDU'
    u.save()
    return Response({'success': True, 'message': 'Utilisateur suspendu.'})


# â”€â”€ ADMIN : CONTRATS â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@api_view(['GET'])
def admin_contrats(request):
    user, err = require_admin(request)
    if err:
        return err

    qs = Contrat.objects.select_related('utilisateur', 'vehicule').order_by('-date_souscription')

    statut = request.GET.get('statut')
    type_a = request.GET.get('type_assurance')
    search = request.GET.get('search')

    if statut and statut != 'TOUS':
        qs = qs.filter(statut=statut)
    if type_a and type_a != 'TOUS':
        qs = qs.filter(type_assurance=type_a)
    if search:
        from django.db.models import Q
        qs = qs.filter(
            Q(numero_contrat__icontains=search) |
            Q(utilisateur__nom__icontains=search) |
            Q(utilisateur__prenom__icontains=search) |
            Q(vehicule__immatriculation__icontains=search)
        )

    data = [{
        'id':             c.id,
        'numero_contrat': c.numero_contrat,
        'client_nom':     f"{c.utilisateur.prenom} {c.utilisateur.nom}",
        'client_tel':     c.utilisateur.telephone,
        'vehicule':       f"{c.vehicule.marque} {c.vehicule.modele} ({c.vehicule.immatriculation})",
        'type_assurance': c.type_assurance,
        'duree_mois':     c.duree_mois,
        'prime_montant':  float(c.prime_montant),
        'date_debut':     str(c.date_debut),
        'date_fin':       str(c.date_fin),
        'statut':         c.statut,
        'date_souscription': str(c.date_souscription)[:10],
    } for c in qs]

    return Response({'success': True, 'contrats': data, 'total': len(data)})


@api_view(['GET', 'PUT'])
def admin_contrat_detail(request, contrat_id):
    user, err = require_admin(request)
    if err:
        return err

    try:
        c = Contrat.objects.get(id=contrat_id)
    except Contrat.DoesNotExist:
        return Response({'success': False, 'message': 'Contrat non trouvÃ©.'}, status=404)

    if request.method == 'GET':
        return Response({'success': True, 'contrat': {
            'id': c.id, 'numero_contrat': c.numero_contrat,
            'statut': c.statut, 'prime_montant': float(c.prime_montant),
        }})

    for field in ['statut']:
        if field in request.data:
            setattr(c, field, request.data[field])
    c.save()
    return Response({'success': True, 'message': 'Contrat mis Ã  jour.'})


# â”€â”€ ADMIN : SINISTRES â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@api_view(['GET'])
def admin_sinistres(request):
    user, err = require_admin(request)
    if err:
        return err

    qs = Sinistre.objects.select_related('utilisateur', 'contrat').order_by('-date_declaration')

    statut = request.GET.get('statut')
    if statut and statut != 'TOUS':
        qs = qs.filter(statut=statut)

    data = [{
        'id':              s.id,
        'numero_sinistre': s.numero_sinistre,
        'client_nom':      f"{s.utilisateur.prenom} {s.utilisateur.nom}",
        'client_tel':      s.utilisateur.telephone,
        'contrat':         s.contrat.numero_contrat,
        'description':     s.description,
        'lieu_accident':   s.lieu_accident or '',
        'date_accident':   str(s.date_accident)[:10],
        'date_declaration':str(s.date_declaration)[:10],
        'statut':          s.statut,
        'montant_estime':  float(s.montant_estime) if s.montant_estime else None,
    } for s in qs]

    return Response({'success': True, 'sinistres': data, 'total': len(data)})


@api_view(['PUT'])
def admin_sinistre_detail(request, sinistre_id):
    user, err = require_admin(request)
    if err:
        return err

    try:
        s = Sinistre.objects.get(id=sinistre_id)
    except Sinistre.DoesNotExist:
        return Response({'success': False, 'message': 'Sinistre non trouvÃ©.'}, status=404)

    nouveau_statut = request.data.get('statut')
    if nouveau_statut:
        ancien_statut = s.statut
        s.statut = nouveau_statut
        if nouveau_statut in ['CLOTURE', 'REJETE']:
            s.date_cloture = timezone.now()
        s.save()

        # Notifier le client
        creer_notification(
            utilisateur = s.utilisateur,
            titre       = f'Sinistre {s.numero_sinistre} â€” Statut mis Ã  jour',
            message     = f'Le statut de votre sinistre est passÃ© de {ancien_statut} Ã  {nouveau_statut}.',
            type_notif  = 'SINISTRE',
        )

    return Response({'success': True, 'message': 'Sinistre mis Ã  jour.'})


# â”€â”€ ADMIN : NOTIFICATIONS â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@api_view(['POST'])
def admin_envoyer_notification(request):
    user, err = require_admin(request)
    if err:
        return err

    titre         = request.data.get('titre', '')
    message       = request.data.get('message', '')
    destinataires = request.data.get('destinataires', 'TOUS')

    if not titre or not message:
        return Response({'success': False, 'message': 'Titre et message requis.'}, status=400)

    if destinataires == 'TOUS':
        users = Utilisateur.objects.filter(statut='ACTIF')
    elif destinataires == 'CLIENTS':
        users = Utilisateur.objects.filter(role='CLIENT', statut='ACTIF')
    elif destinataires == 'AGENTS':
        users = Utilisateur.objects.filter(role='AGENT', statut='ACTIF')
    else:
        users = Utilisateur.objects.filter(statut='ACTIF')

    count = 0
    for u in users:
        creer_notification(utilisateur=u, titre=titre, message=message, type_notif='INFO')
        count += 1

    return Response({'success': True, 'message': f'Notification envoyÃ©e Ã  {count} utilisateur(s).', 'count': count})


@api_view(['GET'])
def admin_notifications_historique(request):
    user, err = require_admin(request)
    if err:
        return err

    notifs = Notification.objects.select_related('utilisateur').order_by('-date_envoi')[:50]
    data = [{
        'id':          n.id,
        'titre':       n.titre,
        'message':     n.message,
        'destinataire': f"{n.utilisateur.prenom} {n.utilisateur.nom}",
        'type_notif':  n.type_notif,
        'lu':          n.lu,
        'date_envoi':  str(n.date_envoi)[:16],
    } for n in notifs]

    return Response({'success': True, 'notifications': data})


# â”€â”€ ADMIN : STATS DASHBOARD â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@api_view(['GET'])
def admin_stats_contrats_mois(request):
    """Retourne le nombre de contrats par mois (6 derniers mois)."""
    user, err = require_admin(request)
    if err:
        return err

    from django.db.models.functions import TruncMonth
    from django.db.models import Count

    stats = (
        Contrat.objects
        .annotate(mois=TruncMonth('date_souscription'))
        .values('mois')
        .annotate(total=Count('id'))
        .order_by('-mois')[:6]
    )

    data = [{'mois': str(s['mois'])[:7], 'total': s['total']} for s in stats]
    return Response({'success': True, 'stats': list(reversed(data))})


