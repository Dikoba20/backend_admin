from rest_framework.decorators import api_view
from rest_framework.response import Response
from django.contrib.auth.hashers import check_password, make_password
from django.utils import timezone
from django.db import IntegrityError
from django.core.files.storage import default_storage
from django.core.files.base    import ContentFile
from datetime import timedelta, date
import random, jwt, uuid, io, base64, requests as req_lib, csv
from django.http import HttpResponse
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
import anthropic
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.conf import settings
import json
from google.genai import types
from google import genai
import PIL.Image
from groq import Groq
from dateutil.relativedelta import relativedelta
  # views.py — endpoint pour recevoir le PIN depuis l'app Flutter
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response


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

def build_url(request, path):
    if not path:
        return ''
    if path.startswith('http'):
        return path
    return request.build_absolute_uri(path)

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

# ── MAPPING APPLICATION → MÉTHODE DB ─────────────────────────────────────────
APP_METHODE_MAP = {
    'bankily':   'BANKILY',
    'masrvi':    'MASRVI',
    'sedad':     'SEDAD',
    'bimbank':   'BIMBANK',
    'click':     'CLICK',
    'rasdi':     'RASDI',
    'mauripost': 'MAURIPOST',
    'attijari':  'ATTIJARI',
}

APP_PREFIX_MAP = {
    'bankily':   'BNK',
    'masrvi':    'MSR',
    'sedad':     'SDD',
    'bimbank':   'BIM',
    'click':     'CLK',
    'rasdi':     'RSD',
    'mauripost': 'MPT',
    'attijari':  'ATT',
}

APP_LABEL_MAP = {
    'bankily':   'Bankily (BPM)',
    'masrvi':    'Masrvi',
    'sedad':     'Sedad (BMCI)',
    'bimbank':   'Bimbank (BIM)',
    'click':     'Click (BNM)',
    'rasdi':     'Rasdi',
    'mauripost': 'MauriPost',
    'attijari':  'Attijari',
}

# URLs des APIs bancaires mauritaniennes
# ✅ À remplacer par les vraies URLs quand tu as les accès
APP_API_URLS = {
    'bankily':   getattr(settings, 'BANKILY_API_URL',   None),
    'masrvi':    getattr(settings, 'MASRVI_API_URL',    None),
    'sedad':     getattr(settings, 'SEDAD_API_URL',     None),
    'bimbank':   getattr(settings, 'BIMBANK_API_URL',   None),
    'click':     getattr(settings, 'CLICK_API_URL',     None),
    'rasdi':     getattr(settings, 'RASDI_API_URL',     None),
    'mauripost': getattr(settings, 'MAURIPOST_API_URL', None),
    'attijari':  getattr(settings, 'ATTIJARI_API_URL',  None),
}

# Clés API bancaires (à configurer dans settings.py)
APP_API_KEYS = {
    'bankily':   getattr(settings, 'BANKILY_API_KEY',   ''),
    'masrvi':    getattr(settings, 'MASRVI_API_KEY',    ''),
    'sedad':     getattr(settings, 'SEDAD_API_KEY',     ''),
    'bimbank':   getattr(settings, 'BIMBANK_API_KEY',   ''),
    'click':     getattr(settings, 'CLICK_API_KEY',     ''),
    'rasdi':     getattr(settings, 'RASDI_API_KEY',     ''),
    'mauripost': getattr(settings, 'MAURIPOST_API_KEY', ''),
    'attijari':  getattr(settings, 'ATTIJARI_API_KEY',  ''),
}

STATUTS_PAYABLES = ['ACCEPTE', 'APPROUVE', 'ACTIF']

def calculer_prime_mauritanie(puissance_cv, nombre_places, type_assurance, duree_mois):
    cv = int(puissance_cv or 7)
    if cv <= 4:      tarif_cv = 400    # 4 000 MRO → 400 MRU
    elif cv <= 6:    tarif_cv = 600
    elif cv <= 7:    tarif_cv = 800
    elif cv <= 10:   tarif_cv = 1_200
    elif cv <= 13:   tarif_cv = 1_600
    elif cv <= 15:   tarif_cv = 2_000
    elif cv <= 20:   tarif_cv = 2_600
    else:            tarif_cv = 3_200

    places = int(nombre_places or 5)
    if places <= 5:    supplement_places = 0
    elif places <= 9:  supplement_places = 300
    elif places <= 15: supplement_places = 700
    elif places <= 30: supplement_places = 1_200
    else:              supplement_places = 1_800

    coef_type   = 2.5 if type_assurance == 'TOUS_RISQUES' else 1.0
    coefs_duree = {3: 0.35, 6: 0.60, 12: 1.00}
    coef_duree  = coefs_duree.get(int(duree_mois), 1.00)
    prime = round((tarif_cv + supplement_places) * coef_type * coef_duree, 2)

    return prime, {
        'tarif_cv':          tarif_cv,
        'supplement_places': supplement_places,
        'coef_type':         coef_type,
        'coef_duree':        coef_duree,
        'puissance_cv':      cv,
        'nombre_places':     places,
    }

def notifier_gestionnaires_paiement(user, contrat, montant, app_paiement, reference, renouvellement=False):
    label_app   = APP_LABEL_MAP.get(app_paiement.lower(), app_paiement.capitalize())
    type_op     = 'Renouvellement' if renouvellement else 'Nouveau paiement'
    emoji       = '🔄' if renouvellement else '💰'

    titre = f'{emoji} {type_op} - {contrat.numero_contrat}'
    message = (
        f"Client     : {user.prenom} {user.nom}\n"
        f"Téléphone  : {user.telephone}\n"
        f"Contrat    : {contrat.numero_contrat}\n"
        f"Type       : {contrat.type_assurance}\n"
        f"Montant    : {montant} MRU\n"
        f"Via        : {label_app}\n"
        f"Référence  : {reference}"
    )

    gestionnaires = Utilisateur.objects.filter(role__in=['AGENT', 'ADMIN'], statut='ACTIF')
    for g in gestionnaires:
        creer_notification(g, titre, message, type_notif='PAIEMENT', lien=f'/contrats/{contrat.id}/')


# ─────────────────────────────────────────────────────────────────────────────
# ✅ NOUVEAU HELPER : appel réel aux APIs bancaires mauritaniennes
# Supporte Bankily, Masrvi, Sedad et toutes les autres apps
# ─────────────────────────────────────────────────────────────────────────────
def appeler_api_banque(app_key, telephone, montant, reference):
    """
    Envoie une demande de paiement à l'API de la banque choisie.
    La banque envoie ensuite une notification push au client pour qu'il valide son PIN.

    Retourne :
        {'success': True,  'transaction_id': '...', 'mode': 'api'}
        {'success': True,  'mode': 'manuel'}   → app sans API connue, acceptation manuelle
        {'success': False, 'message': '...'}   → erreur
    """
    url     = APP_API_URLS.get(app_key)
    api_key = APP_API_KEYS.get(app_key, '')

    # ── Application sans API connue → mode manuel ──────────────────────────────
    # L'agent confirmera le paiement manuellement depuis le dashboard
    if not url:
        return {'success': True, 'mode': 'manuel', 'transaction_id': reference}

    # ── Appel à l'API bancaire ─────────────────────────────────────────────────
    try:
        headers = {'Content-Type': 'application/json'}
        if api_key:
            headers['Authorization'] = f'Bearer {api_key}'

        payload = {
            'phone':     telephone,
            'amount':    float(montant),
            'reference': reference,
            'currency':  'MRU',
        }

        response = req_lib.post(
            url,
            json=payload,
            headers=headers,
            timeout=30,
        )

        if response.status_code in [200, 201]:
            data = response.json()
            # Vérifier le statut selon la réponse de chaque banque
            statut_ok = (
                data.get('status')  in ['SUCCESS', 'PENDING', 'INITIATED', 'OK'] or
                data.get('success') == True or
                data.get('code')    in ['00', '0', 200]
            )
            if statut_ok:
                return {
                    'success':        True,
                    'mode':           'api',
                    'transaction_id': (
                        data.get('transaction_id') or
                        data.get('transactionId') or
                        data.get('id') or
                        reference
                    ),
                }
            else:
                return {
                    'success': False,
                    'message': data.get('message') or data.get('error') or 'Refus bancaire.',
                }
        else:
            return {
                'success': False,
                'message': f'Erreur API banque ({response.status_code}).',
            }

    except req_lib.Timeout:
        return {'success': False, 'message': f'La banque ne répond pas (timeout 30s).'}
    except req_lib.ConnectionError:
        return {'success': False, 'message': f'Impossible de contacter la banque.'}
    except Exception as e:
        return {'success': False, 'message': f'Erreur inattendue : {str(e)}'}


# ── TEST ──────────────────────────────────────────────────────────────────────
@api_view(['GET'])
def test_connection(request):
    return Response({'message': 'AssurAncy API OK !'})

# ── IA GEMINI ─────────────────────────────────────────────────────────────────
@api_view(['POST'])
def ia_verifier_carte_grise(request):
    user, err = get_user_from_token(request)
    if err: return err
    image_base64 = request.data.get('image_base64')
    if not image_base64:
        return Response({'success': False, 'message': 'image_base64 requis.'}, status=400)
    api_key = getattr(settings, 'GEMINI_API_KEY', '')
    if not api_key:
        return Response({'success': False, 'message': 'Cle API Gemini non configuree.'}, status=500)
    try:
        client = genai.Client(api_key=api_key)
        image_data = base64.b64decode(image_base64)
        image      = PIL.Image.open(io.BytesIO(image_data))
        prompt = ('Analyse cette image et reponds UNIQUEMENT en JSON valide sans aucun texte avant ou apres.\n\n'
            'Verifie si c\'est une carte grise mauritanienne.\n'
            'Format JSON:\n{"valide": true/false, "message": "explication", "donnees": {"immatriculation": null,'
            '"chassis": null, "proprietaire": null, "marque": null, "type": null, "genre": null,'
            '"energie": null, "puissance_cv": null, "nombre_places": null, "couleur": null, "annee": null}}\n'
            'Si ce n\'est PAS une carte grise, mets "donnees": null.')
        resp   = client.models.generate_content(model='gemini-1.5-pro', contents=[prompt, image])
        text   = resp.text.replace('```json', '').replace('```', '').strip()
        import json as _json
        result = _json.loads(text)
        return Response({'success': True, **result})
    except Exception as e:
        return Response({'success': False, 'valide': False, 'message': f'Erreur: {str(e)}', 'donnees': None})

@api_view(['POST'])
def ia_verifier_photo_vehicule(request):
    user, err = get_user_from_token(request)
    if err: return err
    image_base64 = request.data.get('image_base64')
    if not image_base64:
        return Response({'success': False, 'message': 'image_base64 requis.'}, status=400)
    api_key = getattr(settings, 'GEMINI_API_KEY', '')
    if not api_key:
        return Response({'success': False, 'message': 'Cle API Gemini non configuree.'}, status=500)
    try:
        client = genai.Client(api_key=api_key)
        image_data = base64.b64decode(image_base64)
        image      = PIL.Image.open(io.BytesIO(image_data))
        resp   = client.models.generate_content(
            model='gemini-1.5-pro',
            contents=[
                'Reponds UNIQUEMENT en JSON. Verifie si cette image montre un vehicule automobile. Format: {"valide": true/false, "message": "explication"}',
                image,
            ],
        )
        text   = resp.text.replace('```json', '').replace('```', '').strip()
        import json as _json
        result = _json.loads(text)
        return Response({'success': True, **result})
    except Exception as e:
        return Response({'success': False, 'valide': False, 'message': f'Erreur: {str(e)}'})

# ── AUTH ──────────────────────────────────────────────────────────────────────
@api_view(['POST'])
def inscription(request):
    serializer = InscriptionSerializer(data=request.data)
    if not serializer.is_valid():
        return Response({'success': False, 'errors': serializer.errors}, status=400)
    data = serializer.validated_data
    otp  = generer_otp()

    photo     = request.FILES.get('photo')
    photo_url = ''

    if photo:
        chemin = f'photos/{photo.name}'
        saved  = default_storage.save(chemin, ContentFile(photo.read()))
        photo_url = default_storage.url(saved)

    try:
        user = Utilisateur.objects.create(
            nom       = data['nom'],
            prenom    = data['prenom'],
            telephone = data['telephone'],
            nni       = data.get('nni', ''),
            email     = data.get('email', ''),
            adresse   = data.get('adresse', ''),
            code_pin  = make_password(data['code_pin']),
            otp_code  = otp,
            otp_expiry= timezone.now() + timedelta(minutes=5),
            otp_verifie = 0,
            statut    = 'INACTIF',
            role      = 'CLIENT',
            photo_url = photo_url,
        )
    except IntegrityError:
        return Response({'success': False, 'message': 'Ce numero ou NNI est deja utilise.'}, status=400)

    print(f"=== OTP INSCRIPTION pour {data['telephone']} : {otp} ===")
    return Response({
        'success'   : True,
        'message'   : 'Compte cree.',
        'otp_debug' : otp,
        'user_id'   : user.id,
        'photo_url' : photo_url,
    }, status=201)


@api_view(['GET', 'PUT'])
def profil(request):
    user, err = get_user_from_token(request)
    if err: return err

    if request.method == 'GET':
        return Response({'success': True, 'user': UtilisateurSerializer(user).data})

    for field in ['nom', 'prenom', 'email', 'adresse', 'langue']:
        if field in request.data:
            setattr(user, field, request.data[field])

    photo = request.FILES.get('photo')
    if photo:
        chemin = f'photos/user_{user.id}/{photo.name}'
        saved  = default_storage.save(chemin, ContentFile(photo.read()))
        user.photo_url = default_storage.url(saved)
    elif 'photo_url' in request.data and request.data['photo_url']:
        user.photo_url = request.data['photo_url']

    user.save()
    return Response({
        'success' : True,
        'message' : 'Profil mis a jour.',
        'user'    : UtilisateurSerializer(user).data,
    })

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
    user.otp_verifie = 1; user.statut = 'ACTIF'; user.save()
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
    otp = generer_otp()
    user.otp_code = otp; user.otp_expiry = timezone.now()+timedelta(minutes=5); user.otp_verifie = 0; user.save()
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

    # Vérifier que l'utilisateur a un vrai email
    if not user.email or '@' not in user.email:
        return Response({
            'success': False,
            'message': 'Aucune adresse email associée à ce compte.'
        }, status=400)

    otp = generer_otp()
    user.otp_code   = otp
    user.otp_expiry = timezone.now() + timedelta(minutes=5)
    user.otp_verifie = 0
    user.save()

    # ── Envoi email réel ──────────────────────────────────────────────────────
    from django.core.mail import send_mail

    sujet  = 'AssurAncy — Code de réinitialisation'
    corps  = (
        f"Bonjour {user.prenom},\n\n"
        f"Votre code de réinitialisation de mot de passe est :\n\n"
        f"    {otp}\n\n"
        f"Ce code est valable 5 minutes.\n"
        f"Si vous n'avez pas demandé cette réinitialisation, ignorez cet email.\n\n"
        f"— L'équipe AssurAncy"
    )

    try:
        send_mail(
            subject      = sujet,
            message      = corps,
            from_email   = settings.DEFAULT_FROM_EMAIL,
            recipient_list = [user.email],
            fail_silently = False,
        )
        email_envoye = True
    except Exception as e:
        print(f"=== ERREUR ENVOI EMAIL : {e} ===")
        email_envoye = False

    print(f"=== OTP RESET pour {user.telephone} ({user.email}) : {otp} ===")

    return Response({
        'success':   True,
        'message':   f'Code envoyé à {user.email}.' if email_envoye else 'Code généré (erreur email).',
        'telephone': user.telephone,
        # Retire otp_debug en production !
        'otp_debug': otp,
    })
@api_view(['POST'])
def verifier_otp_reset(request):
    telephone = request.data.get('telephone','').strip()
    otp_saisi = request.data.get('otp_code','').strip()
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
    user.otp_verifie = 1; user.save()
    reset_token = jwt.encode(
        {'user_id': user.id, 'telephone': user.telephone,
         'action': 'reset_pin', 'exp': timezone.now()+timedelta(minutes=10)},
        settings.SECRET_KEY, algorithm='HS256'
    )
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
        if payload.get('action') != 'reset_pin': raise jwt.InvalidTokenError()
    except jwt.ExpiredSignatureError:
        return Response({'success': False, 'message': 'Token expire.'}, status=401)
    except jwt.InvalidTokenError:
        return Response({'success': False, 'message': 'Token invalide.'}, status=401)
    try:
        user = Utilisateur.objects.get(id=payload['user_id'])
    except Utilisateur.DoesNotExist:
        return Response({'success': False, 'message': 'Utilisateur non trouve.'}, status=404)
    user.code_pin = make_password(nouveau_pin); user.save()
    return Response({'success': True, 'message': 'Code PIN reinitialise avec succes.'})

@api_view(['POST'])
def reinitialiser_mot_de_passe(request):
    reset_token          = request.data.get('reset_token', '').strip()
    nouveau_mot_de_passe = request.data.get('nouveau_mot_de_passe', '').strip()
    confirmer            = request.data.get('confirmer_mot_de_passe', '').strip()
    if not reset_token:
        return Response({'success': False, 'message': 'reset_token requis.'}, status=400)
    if not nouveau_mot_de_passe:
        return Response({'success': False, 'message': 'nouveau_mot_de_passe requis.'}, status=400)
    if confirmer and nouveau_mot_de_passe != confirmer:
        return Response({'success': False, 'message': 'Les mots de passe ne correspondent pas.'}, status=400)
    import re
    if not (6 <= len(nouveau_mot_de_passe) <= 8):
        return Response({'success': False, 'message': 'Le mot de passe doit contenir entre 6 et 8 caracteres.'}, status=400)
    if not re.search(r'[A-Z]', nouveau_mot_de_passe):
        return Response({'success': False, 'message': 'Le mot de passe doit contenir au moins une majuscule.'}, status=400)
    if not re.search(r'[a-z]', nouveau_mot_de_passe):
        return Response({'success': False, 'message': 'Le mot de passe doit contenir au moins une minuscule.'}, status=400)
    if not re.search(r'[0-9]', nouveau_mot_de_passe):
        return Response({'success': False, 'message': 'Le mot de passe doit contenir au moins un chiffre.'}, status=400)
    try:
        payload = jwt.decode(reset_token, settings.SECRET_KEY, algorithms=['HS256'])
        if payload.get('action') != 'reset_pin':
            raise jwt.InvalidTokenError('Action invalide dans le token.')
    except jwt.ExpiredSignatureError:
        return Response({'success': False, 'message': 'Token expire. Recommencez la procedure.'}, status=401)
    except jwt.InvalidTokenError:
        return Response({'success': False, 'message': 'Token invalide.'}, status=401)
    try:
        user = Utilisateur.objects.get(id=payload['user_id'])
    except Utilisateur.DoesNotExist:
        return Response({'success': False, 'message': 'Utilisateur non trouve.'}, status=404)
    user.code_pin = make_password(nouveau_mot_de_passe)
    user.save()
    return Response({'success': True, 'message': 'Mot de passe reinitialise avec succes. Vous pouvez vous connecter.'})

# ── VÉHICULES ─────────────────────────────────────────────────────────────────
@api_view(['GET', 'POST'])
def vehicules(request):
    user, err = get_user_from_token(request)
    if err: return err
    if request.method == 'GET':
        qs = Vehicule.objects.filter(utilisateur=user)
        return Response({'success': True, 'vehicules': VehiculeSerializer(qs, many=True).data})
    serializer = VehiculeCreateSerializer(data=request.data)
    if not serializer.is_valid():
        return Response({'success': False, 'errors': serializer.errors}, status=400)
    data = serializer.validated_data
    try:
        vehicule = Vehicule.objects.create(
            utilisateur=user, marque=data['marque'], modele=data['modele'], annee=data['annee'],
            immatriculation=data['immatriculation'], numero_chassis=data['numero_chassis'],
            valeur_venale=data.get('valeur_venale'), couleur=data.get('couleur',''),
            energie=data.get('energie',''), photo_url=data.get('photo_url',''),
            carte_grise_url=data.get('carte_grise_url',''),
            puissance_cv=int(request.data.get('puissance_cv') or data.get('puissance_cv') or 7),
            nombre_places=int(request.data.get('nombre_places') or data.get('nombre_places') or 5),
            statut='ACTIF',
        )
    except IntegrityError:
        return Response({'success': False, 'message': 'Immatriculation ou chassis deja utilise.'}, status=400)
    return Response({'success': True, 'message': 'Vehicule ajoute.', 'vehicule': VehiculeSerializer(vehicule).data}, status=201)

@api_view(['GET', 'PUT', 'DELETE'])
def vehicule_detail(request, vehicule_id):
    user, err = get_user_from_token(request)
    if err: return err
    try:
        vehicule = Vehicule.objects.get(id=vehicule_id, utilisateur=user)
    except Vehicule.DoesNotExist:
        return Response({'success': False, 'message': 'Vehicule non trouve.'}, status=404)
    if request.method == 'GET':
        return Response({'success': True, 'vehicule': VehiculeSerializer(vehicule).data})
    if request.method == 'PUT':
        for field in ['marque','modele','annee','couleur','energie','photo_url','carte_grise_url','valeur_venale']:
            if field in request.data: setattr(vehicule, field, request.data[field])
        vehicule.save()
        return Response({'success': True, 'message': 'Vehicule mis a jour.', 'vehicule': VehiculeSerializer(vehicule).data})
    vehicule.statut = 'INACTIF'; vehicule.save()
    return Response({'success': True, 'message': 'Vehicule desactive.'})

# ── CONTRATS ──────────────────────────────────────────────────────────────────
@api_view(['GET', 'POST'])
def contrats(request):
    user, err = get_user_from_token(request)
    if err: return err
    if request.method == 'GET':
        qs = Contrat.objects.filter(utilisateur=user).order_by('-date_souscription')
        return Response({'success': True, 'contrats': ContratSerializer(qs, many=True).data})
    data = request.data.copy()
    date_debut = date.today()
    duree_mois = int(data.get('duree_mois', 12))
    date_fin   = date_debut + relativedelta(months=duree_mois)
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
    numero_contrat = 'CTR-' + str(uuid.uuid4()).replace('-', '').upper()[:10]
    contrat = Contrat.objects.create(
        numero_contrat=numero_contrat,
        utilisateur=user, vehicule=vehicule,
        type_assurance=vdata['type_assurance'], duree_mois=vdata['duree_mois'],
        prime_montant=vdata['prime_montant'], date_debut=vdata['date_debut'],
        date_fin=vdata['date_fin'], signature_url=vdata.get('signature_url',''), statut='ACCEPTE',
    )
    return Response({'success': True, 'message': 'Contrat cree.', 'contrat': ContratSerializer(contrat).data}, status=201)

@api_view(['POST'])
def calculer_prime(request):
    user, err = get_user_from_token(request)
    if err: return err
    type_assurance = request.data.get('type_assurance','TIERS')
    vehicule_id    = request.data.get('vehicule_id')
    duree_mois     = int(request.data.get('duree_mois', 12))
    if duree_mois not in [3, 6, 12]:
        return Response({'success': False, 'message': 'Duree invalide. Choisissez 3, 6 ou 12 mois.'}, status=400)
    try:
        vehicule = Vehicule.objects.get(id=vehicule_id, utilisateur=user)
    except Vehicule.DoesNotExist:
        return Response({'success': False, 'message': 'Vehicule non trouve.'}, status=404)
    age = date.today().year - vehicule.annee
    if type_assurance == 'TOUS_RISQUES' and age > 15:
        return Response({
            'success': False,
            'message': f'Vehicule trop ancien ({age} ans) pour Tous Risques. Maximum autorise : 15 ans.'
        }, status=400)
    puissance_cv  = vehicule.puissance_cv  or int(request.data.get('puissance_cv')  or 7)
    nombre_places = vehicule.nombre_places or int(request.data.get('nombre_places') or 5)
    prime, detail = calculer_prime_mauritanie(puissance_cv, nombre_places, type_assurance, duree_mois)
    return Response({'success': True, 'prime_montant': prime, 'detail': {
        'puissance_cv':      detail['puissance_cv'],
        'nombre_places':     detail['nombre_places'],
        'tarif_cv':          detail['tarif_cv'],
        'supplement_places': detail['supplement_places'],
        'coef_type':         detail['coef_type'],
        'coef_duree':        detail['coef_duree'],
        'type_assurance':    type_assurance,
        'duree_mois':        duree_mois,
        'age_vehicule':      age,
    }})

@api_view(['GET', 'PUT'])
def contrat_detail(request, contrat_id):
    user, err = get_user_from_token(request)
    if err: return err
    try:
        contrat = Contrat.objects.get(id=contrat_id, utilisateur=user)
    except Contrat.DoesNotExist:
        return Response({'success': False, 'message': 'Contrat non trouve.'}, status=404)
    if request.method == 'GET':
        return Response({'success': True, 'contrat': ContratSerializer(contrat).data})
    for field in ['statut','signature_url','attestation_pdf_url','qr_code_data']:
        if field in request.data: setattr(contrat, field, request.data[field])
    contrat.save()
    return Response({'success': True, 'message': 'Contrat mis a jour.', 'contrat': ContratSerializer(contrat).data})

# ── ATTESTATION PDF ───────────────────────────────────────────────────────────
@api_view(['GET'])
def attestation_contrat(request, contrat_id):
    user, err = get_user_from_token(request)
    if err: return err
    try:
        contrat = Contrat.objects.get(id=contrat_id, utilisateur=user)
    except Contrat.DoesNotExist:
        return Response({'success': False, 'message': 'Contrat non trouve.'}, status=404)

    vehicule       = contrat.vehicule
    type_assurance = 'Tous Risques' if contrat.type_assurance == 'TOUS_RISQUES' else 'Tiers Simple'
    tous_risques   = contrat.type_assurance == 'TOUS_RISQUES'

    # ── PALETTE sobre et professionnelle ──────────────────────────────────────
    NOIR        = colors.HexColor('#0D0D0D')
    ANTHRACITE  = colors.HexColor('#1C1C1E')
    GRIS_FONCE  = colors.HexColor('#3A3A3C')
    GRIS_MOYEN  = colors.HexColor('#6E6E73')
    GRIS_CLAIR  = colors.HexColor('#F2F2F7')
    GRIS_LIGNE  = colors.HexColor('#D1D1D6')
    OR          = colors.HexColor('#B8860B')
    OR_CLAIR    = colors.HexColor('#FDF6E3')
    VERT        = colors.HexColor('#1A7A4A')
    VERT_CLAIR  = colors.HexColor('#EAF5EF')
    BLANC       = colors.white

    W = 17.5 * cm

    # ── QR CODE ───────────────────────────────────────────────────────────────
    qr_data = (
        f"ASSURANCY|{contrat.numero_contrat}|{vehicule.immatriculation}"
        f"|{contrat.type_assurance}|{contrat.date_debut}|{contrat.date_fin}|{contrat.statut}"
    )
    qr_img    = qrcode.make(qr_data)
    qr_buffer = io.BytesIO()
    qr_img.save(qr_buffer, format='PNG')
    qr_buffer.seek(0)

    # ── STYLES ────────────────────────────────────────────────────────────────
    def S(name, **kw): return ParagraphStyle(name, **kw)

    s_nom_assureur  = S('na',  fontSize=26, textColor=BLANC,       fontName='Helvetica-Bold',   alignment=TA_LEFT,   leading=30)
    s_slogan        = S('sl',  fontSize=8,  textColor=colors.HexColor('#CCCCCC'), fontName='Helvetica', alignment=TA_LEFT, letterSpacing=3)
    s_doc_titre     = S('dt',  fontSize=9,  textColor=colors.HexColor('#AAAAAA'), fontName='Helvetica', alignment=TA_RIGHT, letterSpacing=2)
    s_police_label  = S('pl',  fontSize=8,  textColor=GRIS_MOYEN,  fontName='Helvetica',        alignment=TA_LEFT)
    s_police_val    = S('pv',  fontSize=13, textColor=ANTHRACITE,  fontName='Helvetica-Bold',   alignment=TA_LEFT)
    s_statut        = S('st',  fontSize=9,  textColor=VERT,        fontName='Helvetica-Bold',   alignment=TA_RIGHT)
    s_section       = S('se',  fontSize=7,  textColor=GRIS_MOYEN,  fontName='Helvetica-Bold',   alignment=TA_LEFT,   letterSpacing=2)
    s_label         = S('lb',  fontSize=8,  textColor=GRIS_MOYEN,  fontName='Helvetica')
    s_valeur        = S('vl',  fontSize=9,  textColor=ANTHRACITE,  fontName='Helvetica-Bold')
    s_gar_nom       = S('gn',  fontSize=9,  textColor=GRIS_FONCE,  fontName='Helvetica')
    s_gar_oui       = S('go',  fontSize=10, textColor=VERT,        fontName='Helvetica-Bold',   alignment=TA_CENTER)
    s_gar_non       = S('gnon',fontSize=11, textColor=GRIS_LIGNE,  fontName='Helvetica',        alignment=TA_CENTER)
    s_mention       = S('mn',  fontSize=7,  textColor=GRIS_MOYEN,  fontName='Helvetica',        leading=11)
    s_footer        = S('ft',  fontSize=7,  textColor=colors.HexColor('#999999'), fontName='Helvetica', alignment=TA_CENTER)

    # ── HELPER : ligne de séparation fine ────────────────────────────────────
    def ligne_sep(couleur=GRIS_LIGNE, epaisseur=0.5):
        t = Table([[''] ], colWidths=[W])
        t.setStyle(TableStyle([
            ('LINEABOVE', (0, 0), (-1, 0), epaisseur, couleur),
            ('TOPPADDING', (0, 0), (-1, -1), 0),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ]))
        return t

    # ── HELPER : en-tête de section minimaliste ───────────────────────────────
    def titre_section(texte):
        return Table(
            [[Paragraph(texte.upper(), s_section)]],
            colWidths=[W]
        )

    # ── HELPER : tableau 2 colonnes propre ────────────────────────────────────
    def tableau_2col(lignes):
        """lignes = [(label_g, val_g, label_d, val_d), ...]"""
        rows = []
        for l in lignes:
            rows.append([
                Paragraph(l[0], s_label),
                Paragraph(str(l[1]), s_valeur),
                Paragraph(l[2], s_label),
                Paragraph(str(l[3]), s_valeur),
            ])
        t = Table(rows, colWidths=[3.5*cm, 5.25*cm, 3.5*cm, 5.25*cm])
        t.setStyle(TableStyle([
            ('VALIGN',        (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING',    (0, 0), (-1, -1), 7),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 7),
            ('LEFTPADDING',   (0, 0), (-1, -1), 2),
            ('RIGHTPADDING',  (0, 0), (-1, -1), 2),
            # ligne séparatrice inter-ligne très légère
            *[('LINEBELOW', (0, i), (-1, i), 0.3, GRIS_LIGNE)
              for i in range(len(rows) - 1)],
        ]))
        return t

    # ── CONSTRUCTION ─────────────────────────────────────────────────────────
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        topMargin=0,
        bottomMargin=1.2*cm,
        leftMargin=1.6*cm,
        rightMargin=1.6*cm,
    )
    elems = []

    # ── 1. HEADER SOMBRE ─────────────────────────────────────────────────────
    header = Table(
        [[
            Paragraph('ASSURANCY', s_nom_assureur),
            Paragraph("ATTESTATION D'ASSURANCE\nAUTOMOBILE", s_doc_titre),
        ]],
        colWidths=[9*cm, 8.5*cm],
    )
    header.setStyle(TableStyle([
        ('BACKGROUND',    (0, 0), (-1, -1), ANTHRACITE),
        ('TOPPADDING',    (0, 0), (-1, -1), 22),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 22),
        ('LEFTPADDING',   (0, 0), (0, 0),  20),
        ('RIGHTPADDING',  (-1, 0), (-1, -1), 20),
        ('VALIGN',        (0, 0), (-1, -1), 'MIDDLE'),
        # fine ligne or en bas du header
        ('LINEBELOW',     (0, 0), (-1, -1), 2, OR),
    ]))
    elems.append(header)
    elems.append(Spacer(1, 0.35*cm))

    # ── 2. BANDEAU N° POLICE ─────────────────────────────────────────────────
    bandeau = Table(
        [[
            Table([[
                Paragraph('N° de Police', s_police_label),
                Paragraph(contrat.numero_contrat, s_police_val),
            ]], colWidths=[2.8*cm, 8*cm]),
            Paragraph(f'● Statut : {contrat.statut}', s_statut),
        ]],
        colWidths=[12*cm, 5.5*cm],
    )
    bandeau.setStyle(TableStyle([
        ('BACKGROUND',    (0, 0), (-1, -1), GRIS_CLAIR),
        ('TOPPADDING',    (0, 0), (-1, -1), 12),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 12),
        ('LEFTPADDING',   (0, 0), (0, 0),  16),
        ('RIGHTPADDING',  (-1, 0), (-1, -1), 16),
        ('VALIGN',        (0, 0), (-1, -1), 'MIDDLE'),
        ('BOX',           (0, 0), (-1, -1), 0.5, GRIS_LIGNE),
    ]))
    elems.append(bandeau)
    elems.append(Spacer(1, 0.45*cm))

    # ── 3. ASSURÉ ─────────────────────────────────────────────────────────────
    elems.append(titre_section('Informations de l\'assuré'))
    elems.append(Spacer(1, 0.18*cm))
    elems.append(ligne_sep())
    elems.append(tableau_2col([
        ('Nom complet',  f'{user.prenom} {user.nom}', 'Téléphone', user.telephone),
        ('NNI',          user.nni or '—',             'Email',     user.email or '—'),
    ]))
    elems.append(Spacer(1, 0.45*cm))

    # ── 4. VÉHICULE ───────────────────────────────────────────────────────────
    elems.append(titre_section('Description du véhicule'))
    elems.append(Spacer(1, 0.18*cm))
    elems.append(ligne_sep())
    elems.append(tableau_2col([
        ('Marque',         vehicule.marque,           'Modèle',       vehicule.modele),
        ('Immatriculation',vehicule.immatriculation,  'Année',        str(vehicule.annee)),
        ('N° Châssis',     vehicule.numero_chassis,   'Énergie',      vehicule.energie or '—'),
        ('Puissance',      f'{getattr(vehicule,"puissance_cv","—")} CV',
         'Nb. Places',     str(getattr(vehicule,"nombre_places","—"))),
    ]))
    elems.append(Spacer(1, 0.45*cm))

    # ── 5. CONTRAT ────────────────────────────────────────────────────────────
    elems.append(titre_section('Conditions du contrat'))
    elems.append(Spacer(1, 0.18*cm))
    elems.append(ligne_sep())
    elems.append(tableau_2col([
        ("Type d'assurance", type_assurance,        'Prime totale',      f'{contrat.prime_montant} MRU'),
        ("Date d'effet",     str(contrat.date_debut),"Date d'expiration", str(contrat.date_fin)),
        ('Durée',            f'{contrat.duree_mois} mois', 'Usage',      'Personnel'),
    ]))
    elems.append(Spacer(1, 0.45*cm))

    # ── 6. GARANTIES ─────────────────────────────────────────────────────────
    elems.append(titre_section('Garanties accordées'))
    elems.append(Spacer(1, 0.18*cm))
    elems.append(ligne_sep())
    elems.append(Spacer(1, 0.08*cm))

    garanties = [
        ('Responsabilité Civile (R.C)',  True),
        ('Défense et Recours',           True),
        ('Dommages matériels',           tous_risques),
        ('Incendie',                     tous_risques),
        ('Vol',                          tous_risques),
        ('Bris de glaces',               tous_risques),
    ]

    gar_rows = []
    for nom_g, actif in garanties:
        gar_rows.append([
            Paragraph(nom_g, s_gar_nom),
            Paragraph('✓', s_gar_oui) if actif else Paragraph('—', s_gar_non),
        ])

    t_gar = Table(gar_rows, colWidths=[15*cm, 2.5*cm])
    t_gar.setStyle(TableStyle([
        ('VALIGN',        (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING',    (0, 0), (-1, -1), 7),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 7),
        ('LEFTPADDING',   (0, 0), (0, -1),  2),
        *[('LINEBELOW',   (0, i), (-1, i), 0.3, GRIS_LIGNE)
          for i in range(len(gar_rows) - 1)],
    ]))
    elems.append(t_gar)
    elems.append(Spacer(1, 0.55*cm))

    # ── 7. PIED DE PAGE : QR + mention légale ────────────────────────────────
    elems.append(ligne_sep(OR, 1))
    elems.append(Spacer(1, 0.3*cm))

    qr_rl   = RLImage(qr_buffer, width=2.8*cm, height=2.8*cm)
    mention = Paragraph(
        f'Ce document certifie que le véhicule <b>{vehicule.immatriculation}</b> '
        f'({vehicule.marque} {vehicule.modele}) est couvert par <b>ASSURANCY</b> '
        f'du <b>{contrat.date_debut}</b> au <b>{contrat.date_fin}</b>.<br/><br/>'
        f'Document généré électroniquement — valable sans signature manuscrite. '
        f'La présente attestation est soumise aux conditions générales du contrat.',
        s_mention,
    )
    bloc_bas = Table(
        [[qr_rl, mention]],
        colWidths=[3.4*cm, 14.1*cm],
    )
    bloc_bas.setStyle(TableStyle([
        ('VALIGN',        (0, 0), (-1, -1), 'MIDDLE'),
        ('LEFTPADDING',   (0, 0), (0, 0),  0),
        ('LEFTPADDING',   (1, 0), (1, 0),  16),
        ('TOPPADDING',    (0, 0), (-1, -1), 0),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
    ]))
    elems.append(bloc_bas)
    elems.append(Spacer(1, 0.4*cm))

    # ── 8. FOOTER ─────────────────────────────────────────────────────────────
    footer = Table(
        [[Paragraph(
            f'ASSURANCY — Assurance automobile — Mauritanie  |  Réf : {contrat.numero_contrat}  |  Émis le {date.today()}',
            s_footer,
        )]],
        colWidths=[W],
    )
    footer.setStyle(TableStyle([
        ('TOPPADDING',    (0, 0), (-1, -1), 8),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
        ('LINEABOVE',     (0, 0), (-1, -1), 0.4, GRIS_LIGNE),
    ]))
    elems.append(footer)

    # ── BUILD ─────────────────────────────────────────────────────────────────
    doc.build(elems)
    buffer.seek(0)
    response = HttpResponse(buffer, content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="attestation_{contrat.numero_contrat}.pdf"'
    response['Access-Control-Allow-Origin'] = '*'
    return response
    

@api_view(['GET', 'POST'])
def paiements(request):
    user, err = get_user_from_token(request)
    if err: return err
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
    reference = 'PAY-' + str(uuid.uuid4()).replace('-','').upper()[:12]
    try:
        paiement = Paiement.objects.create(
            contrat=contrat, utilisateur=user, montant=data['montant'],
            methode=data['methode'], reference=reference,
            notes=data.get('notes',''), statut='EN_ATTENTE',
        )
    except IntegrityError as e:
        return Response({'success': False, 'message': f'Erreur paiement : {str(e)}'}, status=400)
    return Response({'success': True, 'message': 'Paiement initie.', 'paiement': PaiementSerializer(paiement).data}, status=201)

@api_view(['GET'])
def paiement_detail(request, paiement_id):
    user, err = get_user_from_token(request)
    if err: return err
    try:
        paiement = Paiement.objects.get(id=paiement_id, utilisateur=user)
    except Paiement.DoesNotExist:
        return Response({'success': False, 'message': 'Paiement non trouve.'}, status=404)
    return Response({'success': True, 'paiement': PaiementSerializer(paiement).data})


# ─────────────────────────────────────────────────────────────────────────────
# ✅ PAIEMENT MOBILE — FLUX CORRIGÉ AVEC VALIDATION PIN RÉELLE
# Bankily / Masrvi / Sedad / Bimbank / Click / MauriPost / Attijari
# ─────────────────────────────────────────────────────────────────────────────

@api_view(['POST'])
def paiement_mobile(request):
    """
    ÉTAPE 1 du flux :
    1. Vérifie le contrat et le montant
    2. Crée le paiement en EN_ATTENTE (pas encore CONFIRME !)
    3. Appelle l'API de la banque → la banque envoie une notification au client
    4. Retourne la référence au Flutter qui va poller le statut
    """
    user, err = get_user_from_token(request)
    if err: return err

    serializer = PaiementMobileSerializer(data=request.data)
    if not serializer.is_valid():
        return Response({'success': False, 'errors': serializer.errors}, status=400)

    data = serializer.validated_data

    # ── Vérification contrat ───────────────────────────────────────────────────
    try:
        contrat = Contrat.objects.get(id=data['contrat_id'], utilisateur=user)
    except Contrat.DoesNotExist:
        return Response({'success': False, 'message': 'Contrat non trouve.'}, status=404)

    deja_paye = Paiement.objects.filter(contrat=contrat, statut='CONFIRME').exists()
    if deja_paye:
        return Response({'success': False, 'message': 'Ce contrat est deja paye.'}, status=400)

    # Paiement déjà en attente pour ce contrat ? (évite les doublons)
    paiement_en_attente = Paiement.objects.filter(
        contrat=contrat,
        statut='EN_ATTENTE',
        date_paiement__gte=timezone.now() - timedelta(minutes=5),
    ).first()
    if paiement_en_attente:
        return Response({
            'success':   True,
            'reference': paiement_en_attente.reference,
            'message':   'Un paiement est déjà en attente. Validez votre PIN.',
        })

    # Statut du contrat payable ?
    if contrat.statut.upper() not in STATUTS_PAYABLES:
        return Response({
            'success': False,
            'message': f'Ce contrat ne peut pas etre paye (statut : {contrat.statut}). '
                       f'Il doit etre accepte par votre agent.',
        }, status=400)

    # Montant correct ?
    if float(data['montant']) != float(contrat.prime_montant):
        return Response({
            'success': False,
            'message': f'Montant incorrect. Prime attendue : {contrat.prime_montant} MRU.',
        }, status=400)

    # ── Résolution application ─────────────────────────────────────────────────
    app_key   = data['app_paiement'].lower()
    methode   = APP_METHODE_MAP.get(app_key)
    if not methode:
        return Response({
            'success': False,
            'message': f"Application non supportee : {data['app_paiement']}.",
        }, status=400)

    prefix    = APP_PREFIX_MAP.get(app_key, 'PAY')
    label_app = APP_LABEL_MAP.get(app_key, data['app_paiement'].capitalize())
    reference = f"{prefix}-{str(uuid.uuid4()).replace('-','').upper()[:10]}"

    # ── ÉTAPE 1 : Créer le paiement EN_ATTENTE ─────────────────────────────────
    # ✅ CORRIGÉ : statut = EN_ATTENTE (pas CONFIRME directement)
    try:
        paiement = Paiement.objects.create(
            contrat           = contrat,
            utilisateur       = user,
            montant           = data['montant'],
            methode           = methode,
            reference         = reference,
            statut            = 'EN_ATTENTE',  # ← EN_ATTENTE jusqu'à validation PIN
            notes=(
                f"Paiement via {label_app} - Tel: {data['telephone']}"
                + (f" - {data['notes']}" if data.get('notes') else '')
            ),
        )
    except IntegrityError as e:
        return Response({'success': False, 'message': f'Erreur lors du paiement : {str(e)}'}, status=400)

    # ── ÉTAPE 2 : Appeler l'API de la banque ───────────────────────────────────
    # ✅ NOUVEAU : la banque va notifier le client pour qu'il saisisse son PIN
    reponse_banque = appeler_api_banque(
        app_key   = app_key,
        telephone = data['telephone'],
        montant   = data['montant'],
        reference = reference,
    )

    if not reponse_banque['success']:
        # L'API banque a refusé → on rejette immédiatement
        paiement.statut = 'REJETE'
        paiement.save()
        return Response({
            'success': False,
            'message': reponse_banque.get('message', 'La banque a refusé la demande.'),
        }, status=400)

    # ── ÉTAPE 3 : Retourner la référence au Flutter ────────────────────────────
    # Le client va maintenant recevoir une notification dans son app bancaire
    # Flutter va poller /paiements/statut/{reference}/ toutes les 5 secondes
    return Response({
        'success':   True,
        'reference': reference,
        'mode':      reponse_banque.get('mode', 'api'),
        'message':   (
            f'Demande envoyée à {label_app}. '
            f'Ouvrez votre application {label_app} et entrez votre PIN pour confirmer.'
        ),
    }, status=201)


# ─────────────────────────────────────────────────────────────────────────────
# ✅ NOUVEAU : Vérifier le statut d'un paiement (polling Flutter)
# Appelé par Flutter toutes les 5 secondes pendant l'attente PIN
# ─────────────────────────────────────────────────────────────────────────────

@api_view(['GET'])
def verifier_statut_paiement(request, reference):
    """
    Retourne le statut actuel d'un paiement identifié par sa référence.
    Flutter appelle cette route en boucle toutes les 5 secondes.

    Réponses possibles :
      {'statut': 'EN_ATTENTE'}                          → le client n'a pas encore tapé son PIN
      {'statut': 'CONFIRME', 'data': {...}}             → PIN validé, succès
      {'statut': 'REJETE',   'message': '...'}          → refusé ou annulé
    """
    user, err = get_user_from_token(request)
    if err: return err

    try:
        paiement = Paiement.objects.get(reference=reference, utilisateur=user)
    except Paiement.DoesNotExist:
        return Response({'success': False, 'message': 'Référence introuvable.'}, status=404)

    if paiement.statut == 'EN_ATTENTE':
        # Vérifier si le paiement n'est pas expiré (10 minutes max)
        expiry = paiement.date_paiement + timedelta(minutes=10)
        if timezone.now() > expiry:
            paiement.statut = 'REJETE'
            paiement.save()
            return Response({
                'statut':  'REJETE',
                'message': 'Délai dépassé. Le paiement a expiré.',
            })
        return Response({'statut': 'EN_ATTENTE'})

    elif paiement.statut == 'CONFIRME':
        return Response({
            'statut': 'CONFIRME',
            'data': {
                'paiement': PaiementSerializer(paiement).data,
                'contrat':  ContratSerializer(paiement.contrat).data,
                'reference': paiement.reference,
            },
        })

    else:  # REJETE, REMBOURSE, etc.
        return Response({
            'statut':  'REJETE',
            'message': 'Paiement refusé ou annulé.',
        })


# ─────────────────────────────────────────────────────────────────────────────
# ✅ NOUVEAU : Annuler un paiement EN_ATTENTE
# Appelé quand le client appuie sur "Annuler" pendant l'attente PIN
# ─────────────────────────────────────────────────────────────────────────────

@api_view(['POST'])
def annuler_paiement(request, reference):
    user, err = get_user_from_token(request)
    if err: return err

    try:
        paiement = Paiement.objects.get(reference=reference, utilisateur=user, statut='EN_ATTENTE')
    except Paiement.DoesNotExist:
        return Response({'success': False, 'message': 'Paiement introuvable ou déjà traité.'}, status=404)

    paiement.statut = 'REJETE'
    paiement.notes  = (paiement.notes or '') + ' | Annulé par le client.'
    paiement.save()

    return Response({'success': True, 'message': 'Paiement annulé.'})


# ─────────────────────────────────────────────────────────────────────────────
# ✅ NOUVEAU : Webhook universel (Bankily / Masrvi / Sedad / toutes apps)
# La banque appelle cette URL après que le client a validé (ou refusé) son PIN
# À configurer dans le portail développeur de chaque banque
# ─────────────────────────────────────────────────────────────────────────────

@api_view(['POST'])
def webhook_paiement(request):
    """
    Endpoint appelé par les banques après validation ou refus du PIN client.

    Corps attendu (format standardisé) :
    {
        "reference":      "BNK-XXXXXXXXXX",
        "status":         "SUCCESS" | "FAILED" | "CANCELLED",
        "transaction_id": "BANQUE-TXN-ID",
        "amount":         16625.00,
        "phone":          "22000000"
    }

    Chaque banque a son propre format → on normalise dans ce webhook.
    """
    raw_data = request.data

    # ── Normalisation des champs selon la banque ───────────────────────────────
    # Bankily utilise 'reference', 'status', 'transaction_id'
    # Masrvi  utilise 'ref', 'statut', 'id_transaction'
    # Sedad   utilise 'payment_ref', 'payment_status', 'sedad_ref'
    reference = (
        raw_data.get('reference') or
        raw_data.get('ref')       or
        raw_data.get('payment_ref') or
        ''
    )

    statut_banque = (
        raw_data.get('status')         or
        raw_data.get('statut')         or
        raw_data.get('payment_status') or
        ''
    ).upper()

    transaction_id = (
        raw_data.get('transaction_id') or
        raw_data.get('id_transaction') or
        raw_data.get('sedad_ref')      or
        ''
    )

    if not reference:
        return Response({'error': 'Référence manquante.'}, status=400)

    # ── Trouver le paiement ────────────────────────────────────────────────────
    try:
        paiement = Paiement.objects.get(reference=reference, statut='EN_ATTENTE')
    except Paiement.DoesNotExist:
        # Déjà traité ou référence inconnue → on répond OK pour éviter les renvois
        return Response({'received': True, 'note': 'Déjà traité ou inconnu.'})

    now = timezone.now()

    if statut_banque in ['SUCCESS', 'APPROVED', 'CONFIRMED', '00', 'OK']:
        # ── ✅ PIN validé → CONFIRME ────────────────────────────────────────────
        paiement.statut            = 'CONFIRME'
        paiement.date_confirmation = now
        if transaction_id:
            paiement.notes = (paiement.notes or '') + f' | TXN: {transaction_id}'
        paiement.save()

        # Mettre le contrat ACTIF
        contrat = paiement.contrat
        contrat.statut = 'ACTIF'
        qr_data = (
            f"ASSURANCY|{contrat.numero_contrat}|{contrat.vehicule.immatriculation}"
            f"|{contrat.type_assurance}|{contrat.date_debut}|{contrat.date_fin}|ACTIF"
        )
        contrat.qr_code_data = qr_data
        contrat.save()

        # Notifier le client
        label_app = APP_LABEL_MAP.get(paiement.methode.lower(), paiement.methode)
        creer_notification(
            paiement.utilisateur,
            f'✅ Paiement confirmé via {label_app}',
            f"Votre paiement de {paiement.montant} MRU pour le contrat "
            f"{contrat.numero_contrat} a été confirmé.\n"
            f"Référence : {reference}\n"
            f"Votre attestation est disponible.",
            type_notif='PAIEMENT',
            lien=f'/contrats/{contrat.id}/',
        )

        # Notifier les agents/admins
        app_key = paiement.methode.lower()
        notifier_gestionnaires_paiement(
            user         = paiement.utilisateur,
            contrat      = contrat,
            montant      = paiement.montant,
            app_paiement = app_key,
            reference    = reference,
        )

    else:
        # ── ❌ PIN refusé ou annulé → REJETE ────────────────────────────────────
        paiement.statut = 'REJETE'
        paiement.notes  = (paiement.notes or '') + f' | Refusé par banque : {statut_banque}'
        paiement.save()

        # Notifier le client
        creer_notification(
            paiement.utilisateur,
            '❌ Paiement refusé',
            f"Votre paiement de {paiement.montant} MRU a été refusé.\n"
            f"Référence : {reference}\n"
            f"Vous pouvez réessayer depuis l'application.",
            type_notif='PAIEMENT',
        )

    return Response({'received': True})


# ─────────────────────────────────────────────────────────────────────────────
# ✅ Renouvellement de contrat (flux identique au paiement mobile)
# ─────────────────────────────────────────────────────────────────────────────

@api_view(['POST'])
def renouveler_contrat(request, contrat_id):
    user, err = get_user_from_token(request)
    if err: return err

    try:
        contrat_ancien = Contrat.objects.get(id=contrat_id, utilisateur=user)
    except Contrat.DoesNotExist:
        return Response({'success': False, 'message': 'Contrat non trouve.'}, status=404)

    app_paiement = request.data.get('app_paiement', '').lower()
    telephone    = request.data.get('telephone', '')

    if not app_paiement:
        return Response({'success': False, 'message': 'app_paiement requis.'}, status=400)
    if not telephone:
        return Response({'success': False, 'message': 'telephone requis.'}, status=400)

    methode = APP_METHODE_MAP.get(app_paiement)
    if not methode:
        return Response({
            'success': False,
            'message': f"Application non supportee : {app_paiement}.",
        }, status=400)

    label_app      = APP_LABEL_MAP.get(app_paiement, app_paiement.capitalize())
    nouvelle_debut = contrat_ancien.date_fin
    duree          = contrat_ancien.duree_mois
    nouvelle_fin   = nouvelle_debut + relativedelta(months=duree)

    numero_renouvellement = 'RNW-' + str(uuid.uuid4()).replace('-', '').upper()[:10]
    nouveau_contrat = Contrat.objects.create(
        numero_contrat = numero_renouvellement,
        utilisateur    = user,
        vehicule       = contrat_ancien.vehicule,
        type_assurance = contrat_ancien.type_assurance,
        duree_mois     = contrat_ancien.duree_mois,
        prime_montant  = contrat_ancien.prime_montant,
        date_debut     = nouvelle_debut,
        date_fin       = nouvelle_fin,
        statut         = 'ACCEPTE',  # accepté, en attente du paiement
    )

    prefix    = APP_PREFIX_MAP.get(app_paiement, 'PAY')
    reference = f"RNW-{prefix}-{str(uuid.uuid4()).replace('-','').upper()[:8]}"

    # Créer le paiement EN_ATTENTE
    try:
        paiement = Paiement.objects.create(
            contrat   = nouveau_contrat,
            utilisateur = user,
            montant   = contrat_ancien.prime_montant,
            methode   = methode,
            reference = reference,
            statut    = 'EN_ATTENTE',
            notes     = f"Renouvellement via {label_app} - Tel: {telephone}",
        )
    except IntegrityError as e:
        nouveau_contrat.delete()
        return Response({'success': False, 'message': f'Erreur renouvellement : {str(e)}'}, status=400)

    # Appeler l'API banque
    reponse_banque = appeler_api_banque(
        app_key   = app_paiement,
        telephone = telephone,
        montant   = float(contrat_ancien.prime_montant),
        reference = reference,
    )

    if not reponse_banque['success']:
        paiement.statut = 'REJETE'
        paiement.save()
        return Response({
            'success': False,
            'message': reponse_banque.get('message', 'La banque a refusé la demande.'),
        }, status=400)

    return Response({
        'success':   True,
        'reference': reference,
        'message':   f'Renouvellement initié via {label_app}. Validez votre PIN.',
        'data': {
            'nouveau_contrat': ContratSerializer(nouveau_contrat).data,
            'paiement':        PaiementSerializer(paiement).data,
        },
    }, status=201)


# ── SINISTRES ─────────────────────────────────────────────────────────────────
@api_view(['GET', 'POST'])
def sinistres(request):
    user, err = get_user_from_token(request)
    if err: return err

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
        return Response({'success': False, 'message': 'Contrat non trouvé.'}, status=404)

    STATUTS_DECLARABLES = ['ACTIF', 'ACCEPTE', 'APPROUVE']
    if contrat.statut.upper() not in STATUTS_DECLARABLES:
        return Response({
            'success': False,
            'message': f'Votre contrat doit être actif ou accepté pour déclarer un sinistre (statut actuel : {contrat.statut}).'
        }, status=400)

    numero_sinistre = 'SIN-' + str(uuid.uuid4()).replace('-', '').upper()[:10]

    sinistre = Sinistre.objects.create(
        numero_sinistre = numero_sinistre,
        contrat         = contrat,
        utilisateur     = user,
        description     = data['description'],
        lieu_accident   = data.get('lieu_accident', ''),
        latitude        = data.get('latitude'),
        longitude       = data.get('longitude'),
        date_accident   = data['date_accident'],
        statut          = 'DECLARE',
    )

    creer_notification(
        user,
        f'Sinistre {numero_sinistre} déclaré',
        f'Votre déclaration de sinistre a été enregistrée. Un agent va prendre en charge votre dossier.',
        type_notif='SINISTRE',
    )

    return Response({
        'success':  True,
        'message':  'Sinistre déclaré avec succès.',
        'sinistre': SinistreSerializer(sinistre).data,
    }, status=201)

@api_view(['GET', 'PUT'])
def sinistre_detail(request, sinistre_id):
    user, err = get_user_from_token(request)
    if err: return err
    try:
        sinistre = Sinistre.objects.get(id=sinistre_id, utilisateur=user)
    except Sinistre.DoesNotExist:
        return Response({'success': False, 'message': 'Sinistre non trouve.'}, status=404)
    if request.method == 'GET':
        return Response({'success': True, 'sinistre': SinistreSerializer(sinistre).data})
    for field in ['description','lieu_accident','latitude','longitude']:
        if field in request.data: setattr(sinistre, field, request.data[field])
    sinistre.save()
    return Response({'success': True, 'message': 'Sinistre mis a jour.', 'sinistre': SinistreSerializer(sinistre).data})

# ── DOCUMENTS ─────────────────────────────────────────────────────────────────
@api_view(['GET', 'POST'])
def documents(request):
    user, err = get_user_from_token(request)
    if err: return err
    if request.method == 'GET':
        qs = Document.objects.filter(utilisateur=user)
        if request.GET.get('contrat_id'):  qs = qs.filter(contrat_id=request.GET['contrat_id'])
        if request.GET.get('vehicule_id'): qs = qs.filter(vehicule_id=request.GET['vehicule_id'])
        if request.GET.get('sinistre_id'): qs = qs.filter(sinistre_id=request.GET['sinistre_id'])
        return Response({'success': True, 'documents': DocumentSerializer(qs, many=True).data})
    type_document = request.data.get('type_document')
    nom_fichier   = request.data.get('nom_fichier')
    if not type_document or not nom_fichier:
        return Response({'success': False, 'message': 'type_document et nom_fichier requis.'}, status=400)
    doc = Document.objects.create(
        utilisateur=user, contrat_id=request.data.get('contrat_id'),
        vehicule_id=request.data.get('vehicule_id'), sinistre_id=request.data.get('sinistre_id'),
        type_document=type_document, nom_fichier=nom_fichier,
        url_fichier=request.data.get('url_fichier','') or f'/media/docs/{nom_fichier}',
        taille_ko=request.data.get('taille_ko'), statut='VALIDE')
    return Response({'success': True, 'document': DocumentSerializer(doc).data}, status=201)

@api_view(['POST'])
def documents_upload(request):
    user, err = get_user_from_token(request)
    if err: return err
    fichier       = request.FILES.get('fichier')
    type_document = request.data.get('type_document','AUTRE')
    if not fichier:
        return Response({'success': False, 'message': 'Fichier manquant.'}, status=400)
    chemin = f'documents/user_{user.id}/{type_document.lower()}_{fichier.name}'
    saved  = default_storage.save(chemin, ContentFile(fichier.read()))
    url    = default_storage.url(saved)
    doc    = Document.objects.create(
        utilisateur=user, vehicule_id=request.data.get('vehicule_id'),
        contrat_id=request.data.get('contrat_id'), sinistre_id=request.data.get('sinistre_id'),
        type_document=type_document, nom_fichier=fichier.name, url_fichier=url,
        taille_ko=fichier.size//1024, statut='VALIDE')
    return Response({'success': True, 'message': 'Document uploade.', 'document': DocumentSerializer(doc).data, 'url': url}, status=201)

@api_view(['GET', 'DELETE'])
def document_detail(request, document_id):
    user, err = get_user_from_token(request)
    if err: return err
    try:
        doc = Document.objects.get(id=document_id, utilisateur=user)
    except Document.DoesNotExist:
        return Response({'success': False, 'message': 'Document non trouve.'}, status=404)
    if request.method == 'GET':
        return Response({'success': True, 'document': DocumentSerializer(doc).data})
    doc.statut = 'REJETE'; doc.save()
    return Response({'success': True, 'message': 'Document supprime.'})

# ── NOTIFICATIONS ─────────────────────────────────────────────────────────────
@api_view(['GET'])
def notifications(request):
    user, err = get_user_from_token(request)
    if err: return err
    qs = Notification.objects.filter(utilisateur=user).order_by('-date_envoi')
    return Response({'success': True, 'notifications': NotificationSerializer(qs, many=True).data})

@api_view(['PUT'])
def marquer_notification_lue(request, notif_id):
    user, err = get_user_from_token(request)
    if err: return err
    try:
        notif = Notification.objects.get(id=notif_id, utilisateur=user)
    except Notification.DoesNotExist:
        return Response({'success': False, 'message': 'Notification non trouvee.'}, status=404)
    notif.lu = 1; notif.date_lecture = timezone.now(); notif.save()
    return Response({'success': True, 'message': 'Notification marquee comme lue.'})

# ── ADMIN HELPER ──────────────────────────────────────────────────────────────
def get_admin_from_token(request):
    user, err = get_user_from_token(request)
    if err: return None, err
    if user.role not in ['ADMIN', 'AGENT']:
        return None, Response({'success': False, 'message': 'Acces reserve aux administrateurs.'}, status=403)
    return user, None

def require_admin(request):
    return get_admin_from_token(request)

# ── ADMIN DASHBOARD ───────────────────────────────────────────────────────────
@api_view(['GET'])
def admin_dashboard(request):
    admin, err = get_admin_from_token(request)
    if err: return err

    from django.db.models import Sum, Q

    today      = date.today()
    debut_mois = today.replace(day=1)
    debut_mois_dt = timezone.make_aware(
        timezone.datetime(today.year, today.month, 1)
    )

    contrats_actifs  = Contrat.objects.filter(statut='ACTIF').count()
    contrats_attente = Contrat.objects.filter(statut='EN_ATTENTE').count()
    contrats_expires = Contrat.objects.filter(statut='EXPIRE').count()
    sinistres_cours  = Sinistre.objects.filter(statut__in=['DECLARE', 'EN_COURS']).count()
    contrats_mois    = Contrat.objects.filter(date_souscription__gte=debut_mois).count()

    total_clients        = Utilisateur.objects.filter(role='CLIENT', statut='ACTIF').count()
    clients_avec_contrat = Contrat.objects.values('utilisateur').distinct().count()

    primes_total = float(
        Paiement.objects.filter(statut='CONFIRME')
        .aggregate(total=Sum('montant'))['total'] or 0
    )

    primes_mois = float(
        Paiement.objects.filter(statut='CONFIRME').filter(
            Q(date_confirmation__gte=debut_mois_dt) |
            Q(date_paiement__gte=debut_mois_dt)
        ).distinct()
        .aggregate(total=Sum('montant'))['total'] or 0
    )

    if primes_mois == 0:
        primes_mois = float(
            Paiement.objects.filter(
                statut='CONFIRME',
                contrat__date_souscription__gte=debut_mois,
            ).aggregate(total=Sum('montant'))['total'] or 0
        )

    repartition_apps = {}
    for app_key, methode in APP_METHODE_MAP.items():
        nb = Paiement.objects.filter(statut='CONFIRME', methode=methode).count()
        if nb > 0:
            repartition_apps[APP_LABEL_MAP[app_key]] = nb

    evolution = []
    for i in range(5, -1, -1):
        d = today - relativedelta(months=i)
        debut = d.replace(day=1)
        fin   = debut + relativedelta(months=1)
        nb = Contrat.objects.filter(
            date_souscription__gte=debut,
            date_souscription__lt=fin
        ).count()
        evolution.append({'mois': debut.strftime('%b'), 'contrats': nb})

    alertes = []
    exp7j = Contrat.objects.filter(statut='ACTIF', date_fin__lte=today + timedelta(days=7)).count()
    if exp7j > 0:
        alertes.append({'type': 'WARNING', 'msg': f'{exp7j} contrat(s) expirent dans 7 jours'})
    sin48h = Sinistre.objects.filter(
        statut='DECLARE',
        date_declaration__lte=timezone.now() - timedelta(hours=48)
    ).count()
    if sin48h > 0:
        alertes.append({'type': 'DANGER', 'msg': f'{sin48h} sinistre(s) sans reponse (+48h)'})
    pay_att = Paiement.objects.filter(statut='EN_ATTENTE').count()
    if pay_att > 0:
        alertes.append({'type': 'INFO', 'msg': f'{pay_att} paiement(s) en attente de PIN'})
    nouveaux = Utilisateur.objects.filter(date_creation__gte=debut_mois).count()
    if nouveaux > 0:
        alertes.append({'type': 'SUCCESS', 'msg': f'{nouveaux} nouveau(x) inscrit(s) ce mois'})

    tous_risques = Contrat.objects.filter(type_assurance='TOUS_RISQUES').count()
    tiers        = Contrat.objects.filter(type_assurance='TIERS').count()
    total_c      = tous_risques + tiers or 1
    d3  = Contrat.objects.filter(duree_mois=3).count()
    d6  = Contrat.objects.filter(duree_mois=6).count()
    d12 = Contrat.objects.filter(duree_mois=12).count()
    total_d = d3 + d6 + d12 or 1

    derniers = Contrat.objects.select_related('utilisateur', 'vehicule').order_by('-date_souscription')[:5]
    derniers_data = [
        {
            'numero':    c.numero_contrat,
            'client':    f'{c.utilisateur.prenom} {c.utilisateur.nom}',
            'telephone': c.utilisateur.telephone,
            'type':      c.type_assurance,
            'prime':     float(c.prime_montant),
            'statut':    c.statut,
        }
        for c in derniers
    ]

    return Response({
        'success': True,
        'kpis': {
            'contrats_actifs':       contrats_actifs,
            'contrats_attente':      contrats_attente,
            'contrats_expires':      contrats_expires,
            'contrats_mois':         contrats_mois,
            'total_clients':         total_clients,
            'clients_avec_contrat':  clients_avec_contrat,
            'sinistres_cours':       sinistres_cours,
            'primes_total':          primes_total,
            'primes_mois':           primes_mois,
        },
        'evolution':         evolution,
        'alertes':           alertes,
        'derniers_contrats': derniers_data,
        'repartition': {
            'tous_risques_pct':  round(tous_risques / total_c * 100),
            'tiers_pct':         round(tiers / total_c * 100),
            'd3_pct':            round(d3 / total_d * 100),
            'd6_pct':            round(d6 / total_d * 100),
            'd12_pct':           round(d12 / total_d * 100),
            'apps':              repartition_apps,
        },
    })

# ── ADMIN UTILISATEURS ────────────────────────────────────────────────────────
@api_view(['GET', 'POST'])
def admin_utilisateurs(request):
    admin, err = get_admin_from_token(request)
    if err: return err
    if request.method == 'GET':
        qs = Utilisateur.objects.all().order_by('-date_creation')
        role = request.GET.get('role'); statut = request.GET.get('statut'); search = request.GET.get('search','')
        if role and role != 'TOUS': qs = qs.filter(role=role)
        if statut: qs = qs.filter(statut=statut)
        if search:
            from django.db.models import Q
            qs = qs.filter(Q(nom__icontains=search)|Q(prenom__icontains=search)|Q(telephone__icontains=search)|Q(email__icontains=search))
        data = [{'id':u.id,'nom':u.nom,'prenom':u.prenom,'telephone':u.telephone,'email':u.email or '',
                 'nni':u.nni or '','role':u.role,'statut':u.statut,'date_creation':str(u.date_creation)[:10]} for u in qs]
        return Response({'success': True, 'utilisateurs': data, 'total': len(data)})
    nom=request.data.get('nom',''); prenom=request.data.get('prenom',''); telephone=request.data.get('telephone','')
    if not nom or not prenom or not telephone:
        return Response({'success': False, 'message': 'Nom, prenom et telephone obligatoires.'}, status=400)
    try:
        u = Utilisateur.objects.create(
            nom=nom, prenom=prenom, telephone=telephone, role=request.data.get('role','CLIENT'),
            email=request.data.get('email',''), nni=request.data.get('nni',''),
            code_pin=make_password(request.data.get('code_pin','0000')), statut='ACTIF', otp_verifie=1)
        return Response({'success': True, 'message': 'Utilisateur cree.', 'utilisateur': UtilisateurSerializer(u).data}, status=201)
    except IntegrityError:
        return Response({'success': False, 'message': 'Telephone ou NNI deja utilise.'}, status=400)

@api_view(['GET', 'PUT', 'DELETE'])
def admin_utilisateur_detail(request, user_id):
    admin, err = get_admin_from_token(request)
    if err: return err
    try:
        u = Utilisateur.objects.get(id=user_id)
    except Utilisateur.DoesNotExist:
        return Response({'success': False, 'message': 'Utilisateur non trouve.'}, status=404)
    if request.method == 'GET':
        return Response({'success': True, 'utilisateur': UtilisateurSerializer(u).data})
    if request.method == 'PUT':
        for field in ['nom','prenom','email','telephone','nni','adresse','role','statut']:
            if field in request.data: setattr(u, field, request.data[field])
        if request.data.get('code_pin'): u.code_pin = make_password(request.data['code_pin'])
        u.save()
        return Response({'success': True, 'message': 'Utilisateur mis a jour.', 'utilisateur': UtilisateurSerializer(u).data})
    u.statut = 'SUSPENDU'; u.save()
    return Response({'success': True, 'message': 'Utilisateur suspendu.'})

# ── ADMIN CONTRATS ────────────────────────────────────────────────────────────
@api_view(['GET'])
def admin_contrats(request):
    admin, err = get_admin_from_token(request)
    if err: return err
    qs = Contrat.objects.select_related('utilisateur','vehicule').order_by('-date_souscription')
    statut=request.GET.get('statut'); type_a=request.GET.get('type_assurance'); search=request.GET.get('search','')
    if statut and statut != 'TOUS': qs = qs.filter(statut=statut)
    if type_a and type_a != 'TOUS': qs = qs.filter(type_assurance=type_a)
    if search:
        from django.db.models import Q
        qs = qs.filter(Q(numero_contrat__icontains=search)|Q(utilisateur__nom__icontains=search)|Q(vehicule__immatriculation__icontains=search))
    data = [{'id':c.id,'numero':c.numero_contrat,'client':f'{c.utilisateur.prenom} {c.utilisateur.nom}',
             'telephone':c.utilisateur.telephone,'type':c.type_assurance,'duree':c.duree_mois,
             'prime':float(c.prime_montant),'statut':c.statut,'date_debut':str(c.date_debut),
             'date_fin':str(c.date_fin),'vehicule':f'{c.vehicule.marque} {c.vehicule.modele}',
             'immat':c.vehicule.immatriculation} for c in qs]
    return Response({'success': True, 'contrats': data, 'total': len(data)})

@api_view(['GET', 'PUT'])
def admin_contrat_detail(request, contrat_id):
    admin, err = get_admin_from_token(request)
    if err: return err
    try:
        c = Contrat.objects.select_related('utilisateur', 'vehicule').get(id=contrat_id)
    except Contrat.DoesNotExist:
        return Response({'success': False, 'message': 'Contrat non trouve.'}, status=404)

    if request.method == 'GET':
        documents = Document.objects.filter(contrat=c)
        paiements = Paiement.objects.filter(contrat=c).order_by('-date_paiement')
        return Response({
            'success': True,
            'contrat': {
                'id':                  c.id,
                'numero_contrat':      c.numero_contrat,
                'type_assurance':      c.type_assurance,
                'duree_mois':          c.duree_mois,
                'prime_montant':       float(c.prime_montant),
                'date_debut':          str(c.date_debut),
                'date_fin':            str(c.date_fin),
                'date_souscription':   str(c.date_souscription),
                'statut':              c.statut,
                'bonus_malus':         float(c.bonus_malus),
                'signature_url':       build_url(request, c.signature_url       or ''),
                'attestation_pdf_url': build_url(request, c.attestation_pdf_url or ''),
                'qr_code_data':        c.qr_code_data or '',
            },
            'client': {
                'id':        c.utilisateur.id,
                'nom':       c.utilisateur.nom,
                'prenom':    c.utilisateur.prenom,
                'telephone': c.utilisateur.telephone,
                'email':     c.utilisateur.email    or '',
                'nni':       c.utilisateur.nni      or '',
                'adresse':   c.utilisateur.adresse  or '',
                'photo_url': build_url(request, c.utilisateur.photo_url or ''),
                'role':      c.utilisateur.role,
                'statut':    c.utilisateur.statut,
            },
            'vehicule': {
                'id':              c.vehicule.id,
                'marque':          c.vehicule.marque,
                'modele':          c.vehicule.modele,
                'annee':           c.vehicule.annee,
                'immatriculation': c.vehicule.immatriculation,
                'numero_chassis':  c.vehicule.numero_chassis,
                'energie':         c.vehicule.energie        or '',
                'couleur':         c.vehicule.couleur         or '',
                'puissance_cv':    c.vehicule.puissance_cv    or 7,
                'nombre_places':   c.vehicule.nombre_places   or 5,
                'valeur_venale':   float(c.vehicule.valeur_venale) if c.vehicule.valeur_venale else 0,
                'photo_url':       build_url(request, c.vehicule.photo_url       or ''),
                'carte_grise_url': build_url(request, c.vehicule.carte_grise_url or ''),
            },
            'documents': DocumentSerializer(documents, many=True).data,
            'paiements': PaiementSerializer(paiements, many=True).data,
        })

    if 'statut' in request.data:
        c.statut = request.data['statut']
        c.save()
    return Response({'success': True, 'message': 'Contrat mis a jour.'})

# ── ADMIN SINISTRES ───────────────────────────────────────────────────────────
@api_view(['GET'])
def admin_sinistres(request):
    admin, err = get_admin_from_token(request)
    if err: return err
    qs = Sinistre.objects.select_related('utilisateur','contrat').order_by('-date_declaration')
    statut = request.GET.get('statut')
    if statut and statut != 'TOUS': qs = qs.filter(statut=statut)
    data = [{'id':s.id,'numero':s.numero_sinistre,'client':f'{s.utilisateur.prenom} {s.utilisateur.nom}',
             'telephone':s.utilisateur.telephone,'description':str(s.description),'lieu':s.lieu_accident or '',
             'date_accident':str(s.date_accident)[:10] if s.date_accident else '',
             'date_decl':str(s.date_declaration)[:10] if s.date_declaration else '',
             'statut':s.statut,'contrat':s.contrat.numero_contrat} for s in qs]
    return Response({'success': True, 'sinistres': data, 'total': len(data)})

@api_view(['PUT'])
def admin_sinistre_detail(request, sinistre_id):
    admin, err = get_admin_from_token(request)
    if err: return err
    try:
        s = Sinistre.objects.get(id=sinistre_id)
    except Sinistre.DoesNotExist:
        return Response({'success': False, 'message': 'Sinistre non trouve.'}, status=404)
    nouveau_statut = request.data.get('statut')
    VALIDES = ['DECLARE','EN_COURS','EXPERTISE','APPROUVE','REJETE','CLOTURE','INDEMNISE']
    if nouveau_statut and nouveau_statut in VALIDES:
        ancien = s.statut; s.statut = nouveau_statut
        if nouveau_statut in ['CLOTURE','REJETE','INDEMNISE']: s.date_cloture = timezone.now()
        s.save()
        creer_notification(s.utilisateur, f'Sinistre {s.numero_sinistre} mis a jour',
            f'Statut: {ancien} -> {nouveau_statut}', type_notif='SINISTRE')
    return Response({'success': True, 'message': 'Sinistre mis a jour.'})

# ── ADMIN NOTIFICATIONS ───────────────────────────────────────────────────────
@api_view(['POST'])
def admin_envoyer_notification(request):
    admin, err = get_admin_from_token(request)
    if err: return err
    titre          = request.data.get('titre', '')
    message        = request.data.get('message', '')
    dest           = request.data.get('destinataires', 'TOUS')
    utilisateur_id = request.data.get('utilisateur_id')
    if not titre or not message:
        return Response({'success': False, 'message': 'Titre et message requis.'}, status=400)
    if dest == 'INDIVIDUEL' or utilisateur_id:
        if not utilisateur_id:
            return Response({'success': False, 'message': 'utilisateur_id requis pour un envoi individuel.'}, status=400)
        try:
            u = Utilisateur.objects.get(id=utilisateur_id, statut='ACTIF')
        except Utilisateur.DoesNotExist:
            return Response({'success': False, 'message': 'Utilisateur non trouve ou inactif.'}, status=404)
        creer_notification(u, titre, message, type_notif='INFO')
        return Response({'success': True, 'message': f'Notification envoyee a {u.prenom} {u.nom}.', 'count': 1, 'nb_destinataires': 1})
    users = Utilisateur.objects.filter(statut='ACTIF') if dest == 'TOUS' else Utilisateur.objects.filter(statut='ACTIF', role=dest)
    nb = 0
    for u in users:
        creer_notification(u, titre, message, type_notif='INFO')
        nb += 1
    return Response({'success': True, 'message': f'Notification envoyee a {nb} utilisateur(s).', 'count': nb, 'nb_destinataires': nb})

@api_view(['GET'])
def admin_notifications_historique(request):
    admin, err = get_admin_from_token(request)
    if err: return err
    from django.db.models import Count, Max
    notifs = Notification.objects.values('titre','type_notif').annotate(nb=Count('id'), derniere=Max('date_envoi')).order_by('-derniere')[:20]
    data = [{'titre':n['titre'],'type_notif':n['type_notif'],'nb':n['nb'],'derniere':str(n['derniere'])[:19]} for n in notifs]
    return Response({'success': True, 'historique': data})

# ── ADMIN EXPORT CSV ──────────────────────────────────────────────────────────
@api_view(['GET'])
def admin_export(request, type_export):
    admin, err = get_admin_from_token(request)
    if err: return err
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{type_export}_{date.today()}.csv"'
    response['Access-Control-Allow-Origin'] = '*'
    response.write('\ufeff')
    writer = csv.writer(response)
    if type_export == 'utilisateurs':
        writer.writerow(['ID','Nom','Prenom','Telephone','Email','NNI','Role','Statut','Date creation'])
        for u in Utilisateur.objects.all().order_by('-date_creation'):
            writer.writerow([u.id,u.nom,u.prenom,u.telephone,u.email,u.nni,u.role,u.statut,str(u.date_creation)[:10]])
    elif type_export == 'contrats':
        writer.writerow(['N Contrat','Client','Telephone','Vehicule','Immat','Type','Duree','Prime MRU','Statut','Debut','Fin'])
        for c in Contrat.objects.select_related('utilisateur','vehicule').order_by('-date_souscription'):
            writer.writerow([c.numero_contrat,f'{c.utilisateur.prenom} {c.utilisateur.nom}',c.utilisateur.telephone,
                f'{c.vehicule.marque} {c.vehicule.modele}',c.vehicule.immatriculation,c.type_assurance,
                c.duree_mois,float(c.prime_montant),c.statut,str(c.date_debut),str(c.date_fin)])
    elif type_export == 'sinistres':
        writer.writerow(['N Sinistre','Contrat','Client','Description','Date accident','Statut'])
        for s in Sinistre.objects.select_related('utilisateur','contrat').order_by('-date_declaration'):
            writer.writerow([s.numero_sinistre,s.contrat.numero_contrat,f'{s.utilisateur.prenom} {s.utilisateur.nom}',
                str(s.description),str(s.date_accident)[:10] if s.date_accident else '',s.statut])
    elif type_export == 'paiements':
        writer.writerow(['Reference','Contrat','Client','Montant MRU','Methode','Statut','Date'])
        for p in Paiement.objects.select_related('contrat','utilisateur').order_by('-date_paiement'):
            date_affichee = p.date_confirmation or p.date_paiement
            writer.writerow([p.reference,p.contrat.numero_contrat,f'{p.utilisateur.prenom} {p.utilisateur.nom}',
                float(p.montant),p.methode,p.statut,str(date_affichee)[:10] if date_affichee else ''])
    elif type_export == 'vehicules':
        writer.writerow(['ID','Marque','Modele','Annee','Immat','Chassis','Energie','Proprietaire','Telephone','Statut'])
        for v in Vehicule.objects.select_related('utilisateur').order_by('-id'):
            writer.writerow([v.id,v.marque,v.modele,v.annee,v.immatriculation,v.numero_chassis,v.energie,
                f'{v.utilisateur.prenom} {v.utilisateur.nom}',v.utilisateur.telephone,v.statut])
    else:
        return Response({'success': False, 'message': 'Type export inconnu.'}, status=400)
    return response

# ── ADMIN TARIFS ──────────────────────────────────────────────────────────────
@api_view(['GET', 'PUT'])
def admin_tarifs(request):
    admin, err = get_admin_from_token(request)
    if err: return err
    if request.method == 'GET':
        return Response({'success': True, 'tarifs': {
            'cv': {'7':8000,'10':12000,'15':18000,'16':25000},
            'places': {'5':0,'9':2000,'10':5000},
            'coef_type': {'TIERS':1.0,'TOUS_RISQUES':2.5},
            'coef_duree': {'3':0.30,'6':0.55,'12':1.00},
        }})
    return Response({'success': True, 'message': 'Tarifs mis a jour.'})

@api_view(['GET'])
def admin_stats_contrats_mois(request):
    admin, err = get_admin_from_token(request)
    if err: return err
    from django.db.models.functions import TruncMonth
    from django.db.models import Count
    stats = (Contrat.objects.annotate(mois=TruncMonth('date_souscription'))
        .values('mois').annotate(total=Count('id')).order_by('-mois')[:6])
    data = [{'mois':str(s['mois'])[:7],'total':s['total']} for s in stats]
    return Response({'success': True, 'stats': list(reversed(data))})

# ── AGENT CONNEXION ───────────────────────────────────────────────────────────
@api_view(['POST'])
def connexion_agent(request):
    email    = request.data.get('email', '').strip()
    password = request.data.get('password', '').strip()
    if not email or not password:
        return Response({'success': False, 'message': 'Email et mot de passe requis.'}, status=400)
    try:
        user = Utilisateur.objects.get(email=email)
    except Utilisateur.DoesNotExist:
        return Response({'success': False, 'message': 'Email ou mot de passe incorrect.'}, status=401)
    if user.role not in ['AGENT', 'ADMIN']:
        return Response({'success': False, 'message': 'Acces refuse. Portail reserve aux agents.'}, status=403)
    if user.statut == 'INACTIF':
        return Response({'success': False, 'message': 'Compte non active.'}, status=403)
    if user.statut == 'SUSPENDU':
        return Response({'success': False, 'message': "Compte suspendu. Contactez l'administrateur."}, status=403)
    if not check_password(password, user.code_pin):
        return Response({'success': False, 'message': 'Email ou mot de passe incorrect.'}, status=401)
    token = generer_token(user)
    return Response({'success': True, 'message': f'Bienvenue {user.prenom} !', 'token': token, 'user': UtilisateurSerializer(user).data})

# ── AGENT CONTRATS ────────────────────────────────────────────────────────────
@api_view(['GET'])
def agent_contrats(request):
    agent, err = get_admin_from_token(request)
    if err: return err
    qs = Contrat.objects.select_related('utilisateur','vehicule').order_by('-date_souscription')
    statut = request.GET.get('statut'); type_a = request.GET.get('type_assurance'); search = request.GET.get('search','')
    if statut and statut != 'TOUS': qs = qs.filter(statut=statut)
    if type_a and type_a != 'TOUS': qs = qs.filter(type_assurance=type_a)
    if search:
        from django.db.models import Q
        qs = qs.filter(Q(numero_contrat__icontains=search)|Q(utilisateur__nom__icontains=search)|Q(utilisateur__prenom__icontains=search)|Q(vehicule__immatriculation__icontains=search))
    data = [{'id':c.id,'numero':c.numero_contrat,'client':f'{c.utilisateur.prenom} {c.utilisateur.nom}',
             'client_id':c.utilisateur.id,'telephone':c.utilisateur.telephone,'email':c.utilisateur.email or '',
             'type':c.type_assurance,'duree':c.duree_mois,'prime':float(c.prime_montant),'statut':c.statut,
             'date_debut':str(c.date_debut),'date_fin':str(c.date_fin),
             'vehicule':f'{c.vehicule.marque} {c.vehicule.modele}','immat':c.vehicule.immatriculation,
             'date_souscription':str(c.date_souscription)[:10]} for c in qs]
    return Response({'success': True, 'contrats': data, 'total': len(data)})

@api_view(['GET', 'PUT'])
def agent_contrat_detail(request, contrat_id):
    agent, err = get_admin_from_token(request)
    if err: return err
    try:
        c = Contrat.objects.select_related('utilisateur','vehicule').get(id=contrat_id)
    except Contrat.DoesNotExist:
        return Response({'success': False, 'message': 'Contrat non trouve.'}, status=404)
    if request.method == 'GET':
        return Response({'success': True, 'contrat': ContratSerializer(c).data})
    nouveau_statut = request.data.get('statut','').strip().upper()
    if nouveau_statut == 'ACTIF': nouveau_statut = 'ACCEPTE'
    STATUTS_AGENT = ['EN_ATTENTE','ACCEPTE','EXPIRE','SUSPENDU','ANNULE']
    if not nouveau_statut:
        return Response({'success': False, 'message': 'Le champ statut est requis.'}, status=400)
    if nouveau_statut not in STATUTS_AGENT:
        return Response({'success': False, 'message': f'Statut invalide : {nouveau_statut}.'}, status=400)
    ancien = c.statut; c.statut = nouveau_statut; c.save()
    if nouveau_statut == 'ACCEPTE':
        titre_notif   = f"Contrat {c.numero_contrat} accepte - Paiement requis"
        message_notif = (
            f"Votre contrat {c.numero_contrat} a ete accepte.\n"
            f"Vous pouvez proceder au paiement de {c.prime_montant} MRU via :\n"
            f"Bankily, Masrvi, Sedad, Bimbank, Click, MauriPost ou Attijari."
        )
    elif nouveau_statut == 'ANNULE':
        titre_notif   = f"Contrat {c.numero_contrat} annule"
        message_notif = f"Votre contrat {c.numero_contrat} a ete annule."
    else:
        titre_notif   = f"Contrat {c.numero_contrat} mis a jour"
        message_notif = f"Statut de votre contrat : {ancien} -> {nouveau_statut}"
    creer_notification(c.utilisateur, titre_notif, message_notif, type_notif='CONTRAT', lien=f'/contrats/{c.id}/')
    return Response({'success': True, 'message': f'Statut mis a jour : {ancien} -> {nouveau_statut}',
        'contrat': {'id':c.id,'numero_contrat':c.numero_contrat,'statut':c.statut,
                    'type_assurance':c.type_assurance,'prime_montant':float(c.prime_montant),
                    'date_debut':str(c.date_debut),'date_fin':str(c.date_fin),
                    'client':f'{c.utilisateur.prenom} {c.utilisateur.nom}','telephone':c.utilisateur.telephone}})

@api_view(['POST'])
def agent_envoyer_message(request):
    agent, err = get_admin_from_token(request)
    if err: return err
    client_id  = request.data.get('client_id')
    message    = request.data.get('message','').strip()
    sujet      = request.data.get('sujet','Message de votre agent').strip()
    contrat_id = request.data.get('contrat_id')
    if not client_id or not message:
        return Response({'success': False, 'message': 'client_id et message requis.'}, status=400)
    try:
        client = Utilisateur.objects.get(id=client_id, role='CLIENT')
    except Utilisateur.DoesNotExist:
        return Response({'success': False, 'message': 'Client non trouve.'}, status=404)
    lien = f'/contrats/{contrat_id}/' if contrat_id else None
    creer_notification(client, titre=sujet, message=f'[Agent {agent.prenom} {agent.nom}] : {message}', type_notif='INFO', lien=lien)
    return Response({'success': True, 'message': f'Message envoye a {client.prenom} {client.nom}.', 'destinataire': f'{client.prenom} {client.nom}'})

@api_view(['GET'])
def agent_messages_client(request, client_id):
    agent, err = get_admin_from_token(request)
    if err: return err
    try:
        client = Utilisateur.objects.get(id=client_id)
    except Utilisateur.DoesNotExist:
        return Response({'success': False, 'message': 'Client non trouve.'}, status=404)
    notifs = Notification.objects.filter(utilisateur=client, type_notif='INFO').order_by('-date_envoi')[:50]
    data = [{'id':n.id,'titre':n.titre,'message':n.message,'lu':bool(n.lu),'date_envoi':str(n.date_envoi)[:19],'role':'AGENT'} for n in notifs]
    return Response({'success': True, 'messages': data, 'client_nom': f'{client.prenom} {client.nom}'})

# ── AGENT SINISTRES ───────────────────────────────────────────────────────────
@api_view(['GET'])
def agent_sinistres(request):
    agent, err = get_admin_from_token(request)
    if err: return err
    qs = Sinistre.objects.select_related('utilisateur','contrat').order_by('-date_declaration')
    statut = request.GET.get('statut')
    if statut and statut != 'TOUS': qs = qs.filter(statut=statut)
    data = [{'id':s.id,'numero':s.numero_sinistre,'client':f'{s.utilisateur.prenom} {s.utilisateur.nom}',
             'client_id':s.utilisateur.id,'telephone':s.utilisateur.telephone,'contrat':s.contrat.numero_contrat,
             'description':str(s.description),'lieu':s.lieu_accident or '',
             'date_accident':str(s.date_accident)[:10] if s.date_accident else '',
             'date_declaration':str(s.date_declaration)[:10] if s.date_declaration else '',
             'statut':s.statut,'montant_estime':float(s.montant_estime) if s.montant_estime else None} for s in qs]
    return Response({'success': True, 'sinistres': data, 'total': len(data)})

@api_view(['PUT'])
def agent_sinistre_detail(request, sinistre_id):
    agent, err = get_admin_from_token(request)
    if err: return err
    try:
        s = Sinistre.objects.select_related('utilisateur').get(id=sinistre_id)
    except Sinistre.DoesNotExist:
        return Response({'success': False, 'message': 'Sinistre non trouve.'}, status=404)
    nouveau_statut = request.data.get('statut')
    STATUTS_VALIDES = ['DECLARE','EN_COURS','EXPERTISE','APPROUVE','REJETE','CLOTURE','INDEMNISE']
    if nouveau_statut and nouveau_statut in STATUTS_VALIDES:
        ancien = s.statut; s.statut = nouveau_statut
        if nouveau_statut in ['CLOTURE','REJETE','INDEMNISE']: s.date_cloture = timezone.now()
        s.save()
        creer_notification(s.utilisateur, f'Sinistre {s.numero_sinistre} mis a jour',
            f'Statut : {ancien} -> {nouveau_statut}', type_notif='SINISTRE', lien=f'/sinistres/{s.id}/')
        return Response({'success': True, 'message': f'Sinistre mis a jour : {nouveau_statut}'})
    return Response({'success': False, 'message': 'Statut invalide.'}, status=400)

# ── EXPERT ────────────────────────────────────────────────────────────────────
def get_expert_from_token(request):
    user, err = get_user_from_token(request)
    if err: return None, err
    if user.role != 'EXPERT':
        return None, Response({'success': False, 'message': 'Acces reserve aux experts.'}, status=403)
    return user, None

@api_view(['GET'])
def expert_sinistres(request):
    expert, err = get_expert_from_token(request)
    if err: return err
    qs = Sinistre.objects.select_related('utilisateur','contrat','contrat__vehicule').filter(expert=expert).order_by('-date_declaration')
    statut = request.GET.get('statut')
    if statut and statut != 'TOUS': qs = qs.filter(statut=statut)
    data = [{'id':s.id,'numero':s.numero_sinistre,'statut':s.statut,'description':str(s.description),
             'lieu_accident':s.lieu_accident or '','latitude':float(s.latitude) if s.latitude else None,
             'longitude':float(s.longitude) if s.longitude else None,
             'date_accident':str(s.date_accident)[:19] if s.date_accident else '',
             'date_declaration':str(s.date_declaration)[:19] if s.date_declaration else '',
             'date_expertise':str(s.date_expertise)[:19] if s.date_expertise else None,
             'date_cloture':str(s.date_cloture)[:19] if s.date_cloture else None,
             'montant_estime':float(s.montant_estime) if s.montant_estime else None,
             'montant_indemnise':float(s.montant_indemnise) if s.montant_indemnise else None,
             'rapport_expert':str(s.rapport_expert) if s.rapport_expert else '',
             'client':{'id':s.utilisateur.id,'nom':s.utilisateur.nom,'prenom':s.utilisateur.prenom,
                       'telephone':s.utilisateur.telephone,'email':s.utilisateur.email or '','adresse':s.utilisateur.adresse or ''},
             'contrat':{'id':s.contrat.id,'numero':s.contrat.numero_contrat,'type_assurance':s.contrat.type_assurance,
                        'date_debut':str(s.contrat.date_debut),'date_fin':str(s.contrat.date_fin)},
             'vehicule':{'marque':s.contrat.vehicule.marque,'modele':s.contrat.vehicule.modele,'annee':s.contrat.vehicule.annee,
                         'immatriculation':s.contrat.vehicule.immatriculation,'couleur':s.contrat.vehicule.couleur or '',
                         'energie':s.contrat.vehicule.energie or '',
                         'valeur_venale':float(s.contrat.vehicule.valeur_venale) if s.contrat.vehicule.valeur_venale else None},
             'documents':[{'id':d.id,'type':d.type_document,'nom':d.nom_fichier,'url':d.url_fichier,'date_upload':str(d.date_upload)[:10]}
                          for d in Document.objects.filter(sinistre=s)]} for s in qs]
    stats = {'total':qs.count(),'en_cours':qs.filter(statut='EN_COURS').count(),
             'expertise':qs.filter(statut='EXPERTISE').count(),'clotures':qs.filter(statut__in=['CLOTURE','INDEMNISE']).count()}
    return Response({'success': True, 'sinistres': data, 'stats': stats})

@api_view(['GET'])
def expert_sinistre_detail(request, sinistre_id):
    expert, err = get_expert_from_token(request)
    if err: return err
    try:
        s = Sinistre.objects.select_related('utilisateur','contrat','contrat__vehicule').get(id=sinistre_id, expert=expert)
    except Sinistre.DoesNotExist:
        return Response({'success': False, 'message': 'Sinistre non trouve ou non assigne.'}, status=404)
    return Response({'success': True, 'sinistre': {
        'id':s.id,'numero':s.numero_sinistre,'statut':s.statut,'description':str(s.description),
        'lieu_accident':s.lieu_accident or '','latitude':float(s.latitude) if s.latitude else None,
        'longitude':float(s.longitude) if s.longitude else None,
        'date_accident':str(s.date_accident)[:19] if s.date_accident else '',
        'date_declaration':str(s.date_declaration)[:19] if s.date_declaration else '',
        'date_expertise':str(s.date_expertise)[:19] if s.date_expertise else None,
        'date_cloture':str(s.date_cloture)[:19] if s.date_cloture else None,
        'montant_estime':float(s.montant_estime) if s.montant_estime else None,
        'montant_indemnise':float(s.montant_indemnise) if s.montant_indemnise else None,
        'rapport_expert':str(s.rapport_expert) if s.rapport_expert else '',
        'client':{'id':s.utilisateur.id,'nom':s.utilisateur.nom,'prenom':s.utilisateur.prenom,
                  'telephone':s.utilisateur.telephone,'email':s.utilisateur.email or '',
                  'adresse':s.utilisateur.adresse or '','nni':s.utilisateur.nni or ''},
        'contrat':{'id':s.contrat.id,'numero':s.contrat.numero_contrat,'type_assurance':s.contrat.type_assurance,
                   'prime_montant':float(s.contrat.prime_montant),'date_debut':str(s.contrat.date_debut),'date_fin':str(s.contrat.date_fin)},
        'vehicule':{'marque':s.contrat.vehicule.marque,'modele':s.contrat.vehicule.modele,'annee':s.contrat.vehicule.annee,
                    'immatriculation':s.contrat.vehicule.immatriculation,'couleur':s.contrat.vehicule.couleur or '',
                    'energie':s.contrat.vehicule.energie or '','numero_chassis':s.contrat.vehicule.numero_chassis,
                    'valeur_venale':float(s.contrat.vehicule.valeur_venale) if s.contrat.vehicule.valeur_venale else None,
                    'puissance_cv':s.contrat.vehicule.puissance_cv,'nombre_places':s.contrat.vehicule.nombre_places},
        'documents':[{'id':d.id,'type':d.type_document,'nom':d.nom_fichier,'url':d.url_fichier,'date_upload':str(d.date_upload)[:10]}
                     for d in Document.objects.filter(sinistre=s)]}})

@api_view(['PUT'])
def expert_soumettre_rapport(request, sinistre_id):
    expert, err = get_expert_from_token(request)
    if err: return err
    try:
        s = Sinistre.objects.select_related('utilisateur').get(id=sinistre_id, expert=expert)
    except Sinistre.DoesNotExist:
        return Response({'success': False, 'message': 'Sinistre non trouve.'}, status=404)
    rapport        = request.data.get('rapport_expert','').strip()
    montant_estime = request.data.get('montant_estime')
    montant_indemn = request.data.get('montant_indemnise')
    nouveau_statut = request.data.get('statut')
    STATUTS_VALIDES = ['EN_COURS','EXPERTISE','APPROUVE','REJETE','CLOTURE','INDEMNISE']
    if not rapport:
        return Response({'success': False, 'message': 'Le rapport est obligatoire.'}, status=400)
    if nouveau_statut and nouveau_statut not in STATUTS_VALIDES:
        return Response({'success': False, 'message': f'Statut invalide : {nouveau_statut}'}, status=400)
    ancien_statut = s.statut; s.rapport_expert = rapport
    if montant_estime  is not None: s.montant_estime    = float(montant_estime)
    if montant_indemn  is not None: s.montant_indemnise = float(montant_indemn)
    if nouveau_statut:
        s.statut = nouveau_statut
        if nouveau_statut == 'EXPERTISE': s.date_expertise = timezone.now()
        if nouveau_statut in ['CLOTURE','INDEMNISE','REJETE']: s.date_cloture = timezone.now()
    s.save()
    creer_notification(s.utilisateur, f'Expertise sinistre {s.numero_sinistre}',
        f"Rapport soumis. Statut : {ancien_statut} -> {s.statut}."
        + (f' Montant estime : {s.montant_estime} MRU.' if s.montant_estime else ''),
        type_notif='SINISTRE', lien=f'/sinistres/{s.id}/')
    return Response({'success': True, 'message': 'Rapport soumis avec succes.',
        'sinistre':{'id':s.id,'statut':s.statut,'rapport_expert':str(s.rapport_expert),
                    'montant_estime':float(s.montant_estime) if s.montant_estime else None,
                    'montant_indemnise':float(s.montant_indemnise) if s.montant_indemnise else None,
                    'date_expertise':str(s.date_expertise)[:19] if s.date_expertise else None,
                    'date_cloture':str(s.date_cloture)[:19] if s.date_cloture else None}})

@api_view(['POST'])
def expert_planifier_rdv(request, sinistre_id):
    expert, err = get_expert_from_token(request)
    if err: return err
    try:
        s = Sinistre.objects.select_related('utilisateur').get(id=sinistre_id, expert=expert)
    except Sinistre.DoesNotExist:
        return Response({'success': False, 'message': 'Sinistre non trouve.'}, status=404)
    date_rdv = request.data.get('date_rdv','').strip()
    lieu_rdv = request.data.get('lieu_rdv','').strip()
    notes    = request.data.get('notes','').strip()
    if not date_rdv or not lieu_rdv:
        return Response({'success': False, 'message': 'date_rdv et lieu_rdv sont obligatoires.'}, status=400)
    if s.statut == 'DECLARE': s.statut = 'EN_COURS'; s.save()
    msg = f"Un rendez-vous d'inspection a ete planifie pour votre sinistre {s.numero_sinistre}.\nDate : {date_rdv}\nLieu : {lieu_rdv}"
    if notes: msg += f'\nNotes : {notes}'
    creer_notification(s.utilisateur, titre=f'RDV Inspection - {s.numero_sinistre}',
        message=msg, type_notif='SINISTRE', lien=f'/sinistres/{s.id}/')
    return Response({'success': True, 'message': 'Rendez-vous planifie. Client notifie.',
        'rdv':{'sinistre_id':s.id,'sinistre_num':s.numero_sinistre,'statut':s.statut,
               'date_rdv':date_rdv,'lieu_rdv':lieu_rdv,'notes':notes,
               'client':f'{s.utilisateur.prenom} {s.utilisateur.nom}','telephone':s.utilisateur.telephone}})

@api_view(['PUT'])
def expert_cloturer(request, sinistre_id):
    expert, err = get_expert_from_token(request)
    if err: return err
    try:
        s = Sinistre.objects.select_related('utilisateur').get(id=sinistre_id, expert=expert)
    except Sinistre.DoesNotExist:
        return Response({'success': False, 'message': 'Sinistre non trouve.'}, status=404)
    statut_final  = request.data.get('statut_final','CLOTURE')
    notes_cloture = request.data.get('notes_cloture','').strip()
    STATUTS_FINAUX = ['CLOTURE','INDEMNISE','REJETE']
    if statut_final not in STATUTS_FINAUX:
        return Response({'success': False, 'message': f'Statut final invalide. Valeurs acceptees : {STATUTS_FINAUX}'}, status=400)
    ancien = s.statut; s.statut = statut_final; s.date_cloture = timezone.now()
    if notes_cloture and s.rapport_expert:
        s.rapport_expert = str(s.rapport_expert) + f'\n\n[Cloture] {notes_cloture}'
    elif notes_cloture:
        s.rapport_expert = f'[Cloture] {notes_cloture}'
    s.save()
    messages_statut = {
        'CLOTURE':   'Votre dossier sinistre a ete cloture.',
        'INDEMNISE': f'Votre dossier a ete cloture avec indemnisation.' + (f' Montant : {s.montant_indemnise} MRU.' if s.montant_indemnise else ''),
        'REJETE':    'Votre dossier sinistre a ete rejete apres expertise.',
    }
    creer_notification(s.utilisateur, titre=f'Dossier sinistre {s.numero_sinistre} cloture',
        message=messages_statut[statut_final], type_notif='SINISTRE', lien=f'/sinistres/{s.id}/')
    return Response({'success': True, 'message': f'Dossier cloture : {statut_final}',
        'sinistre':{'id':s.id,'statut':s.statut,'date_cloture':str(s.date_cloture)[:19]}})

# ── FCM TOKEN ─────────────────────────────────────────────────────────────────
@api_view(['POST'])
def update_fcm_token(request):
    user, err = get_user_from_token(request)
    if err: return err
    fcm_token = request.data.get('fcm_token','').strip()
    if not fcm_token:
        return Response({'success': False, 'message': 'fcm_token requis.'}, status=400)
    user.fcm_token = fcm_token
    user.save(update_fields=['fcm_token'])
    return Response({'success': True, 'message': 'Token FCM mis a jour avec succes.'})

# ── CHAT IA ───────────────────────────────────────────────────────────────────
groq_client = Groq(api_key=settings.GROQ_API_KEY)

@api_view(['POST'])
def chat(request):
    user_message = request.data.get("message", "")
    if not user_message:
        return Response({"error": "Message vide"}, status=400)
    try:
        response = groq_client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=[
                {"role": "system", "content": """Tu es un assistant spécialisé en assurance automobile.
                Tu aides les clients à comprendre leurs contrats, déclarer des sinistres,
                choisir une formule et répondre à toutes leurs questions.
                Réponds toujours en français, de façon claire et professionnelle."""},
                {"role": "user", "content": user_message}
            ]
        )
        return Response({"reply": response.choices[0].message.content})
    except Exception as e:
        return Response({"error": str(e)}, status=500)

@api_view(['POST'])
def confirmer_paiement_manuel(request, reference):
    """Pour tests : simule la validation PIN côté banque."""
    admin, err = get_admin_from_token(request)
    if err: return err

    try:
        paiement = Paiement.objects.get(reference=reference, statut='EN_ATTENTE')
    except Paiement.DoesNotExist:
        return Response({'success': False, 'message': 'Paiement introuvable.'}, status=404)

    paiement.statut = 'CONFIRME'
    paiement.date_confirmation = timezone.now()
    paiement.save()

    contrat = paiement.contrat
    contrat.statut = 'ACTIF'
    contrat.save()

    return Response({'success': True, 'message': f'Paiement {reference} confirmé.'})


@api_view(['POST'])
def soumettre_pin(request, reference):
    user, err = get_user_from_token(request)
    if err: return err

    pin = request.data.get('pin', '').strip()
    if not pin or len(pin) != 4:
        return Response({'success': False, 'message': 'PIN invalide'}, status=400)

    try:
        paiement = Paiement.objects.get(reference=reference, statut='EN_ATTENTE')
    except Paiement.DoesNotExist:
        return Response({'success': False, 'message': 'Paiement introuvable'}, status=404)

    # Vérifier que ce paiement appartient bien à l'utilisateur
    if paiement.utilisateur != user:
        return Response({'success': False, 'message': 'Non autorisé'}, status=403)

    # Vérifier le PIN de l'utilisateur
    from django.contrib.auth.hashers import check_password
    if not check_password(pin, user.code_pin):
        return Response({'success': False, 'message': 'PIN incorrect. Réessayez.'}, status=401)

    # PIN correct → confirmer
    paiement.statut = 'CONFIRME'
    paiement.date_confirmation = timezone.now()
    paiement.save()

    contrat = paiement.contrat
    contrat.statut = 'ACTIF'
    contrat.save()

    creer_notification(
        user,
        '✅ Paiement confirmé',
        f'Paiement de {paiement.montant} MRU confirmé pour le contrat {contrat.numero_contrat}.',
        type_notif='PAIEMENT',
    )

    return Response({
        'success': True,
        'data': {
            'paiement': PaiementSerializer(paiement).data,
            'contrat':  ContratSerializer(contrat).data,
            'reference': paiement.reference,
        }
    })

    