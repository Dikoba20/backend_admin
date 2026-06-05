from rest_framework import serializers
from .models import Utilisateur, Vehicule, Contrat, Paiement, Sinistre, Document, Notification


# ── UTILISATEUR ───────────────────────────────────────────────────────────────

class UtilisateurSerializer(serializers.ModelSerializer):
    class Meta:
        model  = Utilisateur
        fields = ['id', 'nom', 'prenom', 'telephone', 'email', 'nni',
                  'adresse', 'photo_url', 'role', 'statut', 'langue',
                  'date_creation', 'date_modification']


class InscriptionSerializer(serializers.Serializer):
    nom       = serializers.CharField(max_length=100)
    prenom    = serializers.CharField(max_length=100)
    telephone = serializers.CharField(max_length=20)
    email     = serializers.EmailField(required=False, allow_blank=True)
    nni       = serializers.CharField(max_length=20, required=False, allow_blank=True)
    code_pin  = serializers.CharField(min_length=4, max_length=10)


class ConnexionSerializer(serializers.Serializer):
    telephone = serializers.CharField(max_length=20)
    code_pin  = serializers.CharField(max_length=10)


class OTPVerificationSerializer(serializers.Serializer):
    telephone = serializers.CharField(max_length=20)
    otp_code  = serializers.CharField(max_length=10)


class ReinitialisationPinSerializer(serializers.Serializer):
    reset_token   = serializers.CharField()
    nouveau_pin   = serializers.CharField(min_length=4, max_length=10)
    confirmer_pin = serializers.CharField(min_length=4, max_length=10)


# ── VEHICULE ──────────────────────────────────────────────────────────────────

class VehiculeSerializer(serializers.ModelSerializer):
    class Meta:
        model  = Vehicule
        fields = '__all__'


class VehiculeCreateSerializer(serializers.Serializer):
    marque          = serializers.CharField(max_length=100)
    modele          = serializers.CharField(max_length=100)
    annee           = serializers.IntegerField()
    immatriculation = serializers.CharField(max_length=50)
    numero_chassis  = serializers.CharField(max_length=100)

    # ✅ CORRECTION : ajout puissance_cv et nombre_places
    # Ces champs existent dans la table VEHICULES Oracle
    # et sont utilisés pour le calcul de la prime
    puissance_cv    = serializers.IntegerField(required=False, default=7)
    nombre_places   = serializers.IntegerField(required=False, default=5)

    valeur_venale   = serializers.DecimalField(
        max_digits=12, decimal_places=2, required=False)
    couleur         = serializers.CharField(
        max_length=50, required=False, allow_blank=True)
    energie         = serializers.ChoiceField(
        choices=['ESSENCE', 'DIESEL', 'ELECTRIQUE', 'HYBRIDE', 'AUTRE'],
        required=False,
    )
    photo_url       = serializers.CharField(
        max_length=500, required=False, allow_blank=True)
    carte_grise_url = serializers.CharField(
        max_length=500, required=False, allow_blank=True)


# ── CONTRAT ───────────────────────────────────────────────────────────────────

class ContratSerializer(serializers.ModelSerializer):
    utilisateur_detail = UtilisateurSerializer(source='utilisateur', read_only=True)
    vehicule_detail    = VehiculeSerializer(source='vehicule', read_only=True)

    class Meta:
        model  = Contrat
        fields = '__all__'


class ContratCreateSerializer(serializers.Serializer):
    vehicule_id    = serializers.IntegerField()
    type_assurance = serializers.ChoiceField(choices=['TOUS_RISQUES', 'TIERS'])
    # ✅ 3 mois inclus — conforme à la contrainte Oracle CHECK (duree_mois IN (3, 6, 12))
    duree_mois     = serializers.ChoiceField(choices=[3, 6, 12], default=12)
    prime_montant  = serializers.DecimalField(max_digits=12, decimal_places=2)
    date_debut     = serializers.DateField(required=False)
    date_fin       = serializers.DateField(required=False)
    signature_url  = serializers.CharField(
        max_length=500, required=False, allow_blank=True)


# ── PAIEMENT ──────────────────────────────────────────────────────────────────

class PaiementSerializer(serializers.ModelSerializer):
    contrat_numero = serializers.CharField(source='contrat.numero_contrat', read_only=True)
    contrat_type   = serializers.CharField(source='contrat.type_assurance', read_only=True)

    class Meta:
        model  = Paiement
        fields = '__all__'


class PaiementCreateSerializer(serializers.Serializer):
    contrat_id = serializers.IntegerField()
    montant    = serializers.DecimalField(max_digits=12, decimal_places=2)
    # ✅ CORRECTION : liste synchronisée avec la contrainte Oracle check_methode_paiement
    # RASDI ajouté pour correspondre au serializer mobile
    methode    = serializers.ChoiceField(
        choices=[
            'BANKILY',
            'MASRVI',
            'SEDAD',
            'BIMBANK',
            'CLICK',
            'RASDI',      # ✅ ajouté — doit aussi être ajouté dans Oracle
            'MAURIPOST',
            'ATTIJARI',
            'VIREMENT',
            'ESPECES',
            'CARTE',
        ],
        required=False,
        default='MASRVI',
    )
    notes      = serializers.CharField(max_length=500, required=False, allow_blank=True)


class PaiementMobileSerializer(serializers.Serializer):
    contrat_id   = serializers.IntegerField()
    telephone    = serializers.CharField(max_length=20)
    montant      = serializers.DecimalField(max_digits=12, decimal_places=2)
    # ✅ CORRECTION : liste synchronisée avec Oracle et PaiementCreateSerializer
    app_paiement = serializers.ChoiceField(choices=[
        'bankily',
        'masrvi',
        'sedad',
        'bimbank',
        'rasdi',      # ✅ présent — Oracle doit aussi l'avoir (voir correction SQL)
        'click',
        'mauripost',
        'attijari',
    ])
    notes        = serializers.CharField(max_length=500, required=False, allow_blank=True)
    # Note: app_paiement est converti en methode via APP_METHODE_MAP dans views.py


# ── SINISTRE ──────────────────────────────────────────────────────────────────

class SinistreSerializer(serializers.ModelSerializer):
    class Meta:
        model  = Sinistre
        fields = '__all__'


class SinistreCreateSerializer(serializers.Serializer):
    contrat_id    = serializers.IntegerField()
    description   = serializers.CharField()
    lieu_accident = serializers.CharField(max_length=500, required=False, allow_blank=True)
    latitude      = serializers.DecimalField(
        max_digits=10, decimal_places=7, required=False)
    longitude     = serializers.DecimalField(
        max_digits=10, decimal_places=7, required=False)
    date_accident = serializers.DateTimeField()


# ── DOCUMENT ──────────────────────────────────────────────────────────────────

class DocumentSerializer(serializers.ModelSerializer):
    class Meta:
        model  = Document
        fields = '__all__'


# ── NOTIFICATION ──────────────────────────────────────────────────────────────

class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model  = Notification
        fields = '__all__'