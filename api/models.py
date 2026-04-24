from django.db import models


class Utilisateur(models.Model):
    id                = models.AutoField(primary_key=True, db_column='ID')
    nom               = models.CharField(max_length=100, db_column='NOM')
    prenom            = models.CharField(max_length=100, db_column='PRENOM')
    telephone         = models.CharField(max_length=20, unique=True, db_column='TELEPHONE')
    email             = models.CharField(max_length=150, null=True, blank=True, db_column='EMAIL')
    nni               = models.CharField(max_length=20, null=True, blank=True, db_column='NNI')
    adresse           = models.CharField(max_length=255, null=True, blank=True, db_column='ADRESSE')
    photo_url         = models.CharField(max_length=500, null=True, blank=True, db_column='PHOTO_URL')
    code_pin          = models.CharField(max_length=255, db_column='CODE_PIN')
    role              = models.CharField(max_length=20, default='CLIENT', db_column='ROLE')
    statut            = models.CharField(max_length=20, default='ACTIF', db_column='STATUT')
    otp_code          = models.CharField(max_length=10, null=True, blank=True, db_column='OTP_CODE')
    otp_expiry        = models.DateTimeField(null=True, blank=True, db_column='OTP_EXPIRY')
    otp_verifie       = models.IntegerField(default=0, db_column='OTP_VERIFIE')
    langue            = models.CharField(max_length=5, default='FR', db_column='LANGUE')
    date_creation     = models.DateTimeField(auto_now_add=True, db_column='DATE_CREATION')
    date_modification = models.DateTimeField(auto_now=True, db_column='DATE_MODIFICATION')

    class Meta:
        db_table = 'UTILISATEURS'
        managed  = False

    def __str__(self):
        return f"{self.prenom} {self.nom} ({self.telephone})"


class Vehicule(models.Model):
    id               = models.AutoField(primary_key=True, db_column='ID')
    utilisateur      = models.ForeignKey(Utilisateur, on_delete=models.CASCADE, db_column='UTILISATEUR_ID')
    marque           = models.CharField(max_length=100, db_column='MARQUE')
    modele           = models.CharField(max_length=100, db_column='MODELE')
    annee            = models.IntegerField(db_column='ANNEE')
    immatriculation  = models.CharField(max_length=50, unique=True, db_column='IMMATRICULATION')
    numero_chassis   = models.CharField(max_length=100, unique=True, db_column='NUMERO_CHASSIS')
    valeur_venale    = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, db_column='VALEUR_VENALE')
    couleur          = models.CharField(max_length=50, null=True, blank=True, db_column='COULEUR')
    energie          = models.CharField(max_length=20, null=True, blank=True, db_column='ENERGIE')
    puissance_cv     = models.IntegerField(null=True, blank=True, default=7, db_column='PUISSANCE_CV')
    nombre_places    = models.IntegerField(null=True, blank=True, default=5, db_column='NOMBRE_PLACES')
    photo_url        = models.CharField(max_length=500, null=True, blank=True, db_column='PHOTO_URL')
    carte_grise_url  = models.CharField(max_length=500, null=True, blank=True, db_column='CARTE_GRISE_URL')
    statut           = models.CharField(max_length=20, default='ACTIF', db_column='STATUT')
    date_creation    = models.DateTimeField(auto_now_add=True, db_column='DATE_CREATION')

    class Meta:
        db_table = 'VEHICULES'
        managed  = False

    def __str__(self):
        return f"{self.marque} {self.modele} - {self.immatriculation}"


class Contrat(models.Model):
    id                  = models.AutoField(primary_key=True, db_column='ID')
    numero_contrat      = models.CharField(max_length=50, unique=True, db_column='NUMERO_CONTRAT')
    utilisateur         = models.ForeignKey(Utilisateur, on_delete=models.PROTECT, related_name='contrats', db_column='UTILISATEUR_ID')
    vehicule            = models.ForeignKey(Vehicule, on_delete=models.PROTECT, db_column='VEHICULE_ID')
    agent               = models.ForeignKey(Utilisateur, on_delete=models.SET_NULL, null=True, blank=True, related_name='contrats_agent', db_column='AGENT_ID')
    type_assurance      = models.CharField(max_length=20, db_column='TYPE_ASSURANCE')
    duree_mois          = models.IntegerField(default=12, db_column='DUREE_MOIS')
    prime_montant       = models.DecimalField(max_digits=12, decimal_places=2, db_column='PRIME_MONTANT')
    date_debut          = models.DateField(db_column='DATE_DEBUT')
    date_fin            = models.DateField(db_column='DATE_FIN')
    date_souscription   = models.DateTimeField(auto_now_add=True, db_column='DATE_SOUSCRIPTION')
    statut              = models.CharField(max_length=20, default='EN_ATTENTE', db_column='STATUT')
    qr_code_data        = models.CharField(max_length=500, null=True, blank=True, db_column='QR_CODE_DATA')
    attestation_pdf_url = models.CharField(max_length=500, null=True, blank=True, db_column='ATTESTATION_PDF_URL')
    signature_url       = models.CharField(max_length=500, null=True, blank=True, db_column='SIGNATURE_URL')
    bonus_malus         = models.DecimalField(max_digits=5, decimal_places=2, default=1.0, db_column='BONUS_MALUS')
    date_modification   = models.DateTimeField(auto_now=True, db_column='DATE_MODIFICATION')

    class Meta:
        db_table = 'CONTRATS'
        managed  = False

    def __str__(self):
        return f"{self.numero_contrat} - {self.statut}"


class Paiement(models.Model):
    # ✅ Méthodes acceptées par la contrainte Oracle CHK_METHODE_PAIEMENT_V2
    METHODES_CHOICES = [
        ('MASRVI',    'Masrvi'),
        ('VIREMENT',  'Virement'),
        ('ESPECES',   'Espèces'),
        ('CARTE',     'Carte bancaire'),
        ('BANKILY',   'Bankily'),
        ('SEDAD',     'Sedad'),
        ('BIMBANK',   'Bimbank'),
        ('CLICK',     'Click'),
        ('MAURIPOST', 'MauriPost'),
        ('ATTIJARI',  'Attijari'),
        ('RASDI',     'Rasdi'),
    ]

    # ✅ Statuts acceptés par la contrainte Oracle SYS_C008478
    STATUTS_CHOICES = [
        ('EN_ATTENTE', 'En attente'),
        ('CONFIRME',   'Confirmé'),
        ('REJETE',     'Rejeté'),
        ('REMBOURSE',  'Remboursé'),
    ]

    id                = models.AutoField(primary_key=True, db_column='ID')
    contrat           = models.ForeignKey(Contrat, on_delete=models.PROTECT, db_column='CONTRAT_ID')
    utilisateur       = models.ForeignKey(Utilisateur, on_delete=models.PROTECT, db_column='UTILISATEUR_ID')
    montant           = models.DecimalField(max_digits=12, decimal_places=2, db_column='MONTANT')
    methode           = models.CharField(max_length=30, choices=METHODES_CHOICES, db_column='METHODE')
    reference         = models.CharField(max_length=100, unique=True, db_column='REFERENCE')
    statut            = models.CharField(max_length=20, choices=STATUTS_CHOICES, default='EN_ATTENTE', db_column='STATUT')
    date_paiement     = models.DateTimeField(auto_now_add=True, db_column='DATE_PAIEMENT')
    date_confirmation = models.DateTimeField(null=True, blank=True, db_column='DATE_CONFIRMATION')
    recu_url          = models.CharField(max_length=500, null=True, blank=True, db_column='RECU_URL')
    notes             = models.CharField(max_length=500, null=True, blank=True, db_column='NOTES')

    class Meta:
        db_table = 'PAIEMENTS'
        managed  = False

    def __str__(self):
        return f"{self.reference} - {self.montant} MRU"


class Sinistre(models.Model):
    id                = models.AutoField(primary_key=True, db_column='ID')
    numero_sinistre   = models.CharField(max_length=50, unique=True, db_column='NUMERO_SINISTRE')
    contrat           = models.ForeignKey(Contrat, on_delete=models.PROTECT, db_column='CONTRAT_ID')
    utilisateur       = models.ForeignKey(Utilisateur, on_delete=models.PROTECT, related_name='sinistres', db_column='UTILISATEUR_ID')
    expert            = models.ForeignKey(Utilisateur, on_delete=models.SET_NULL, null=True, blank=True, related_name='sinistres_expert', db_column='EXPERT_ID')
    description       = models.TextField(db_column='DESCRIPTION')
    lieu_accident     = models.CharField(max_length=500, null=True, blank=True, db_column='LIEU_ACCIDENT')
    latitude          = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True, db_column='LATITUDE')
    longitude         = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True, db_column='LONGITUDE')
    date_accident     = models.DateTimeField(db_column='DATE_ACCIDENT')
    date_declaration  = models.DateTimeField(auto_now_add=True, db_column='DATE_DECLARATION')
    statut            = models.CharField(max_length=30, default='DECLARE', db_column='STATUT')
    montant_estime    = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, db_column='MONTANT_ESTIME')
    montant_indemnise = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, db_column='MONTANT_INDEMNISE')
    rapport_expert    = models.TextField(null=True, blank=True, db_column='RAPPORT_EXPERT')
    date_expertise    = models.DateTimeField(null=True, blank=True, db_column='DATE_EXPERTISE')
    date_cloture      = models.DateTimeField(null=True, blank=True, db_column='DATE_CLOTURE')
    date_modification = models.DateTimeField(auto_now=True, db_column='DATE_MODIFICATION')

    class Meta:
        db_table = 'SINISTRES'
        managed  = False

    def __str__(self):
        return f"{self.numero_sinistre} - {self.statut}"


class Document(models.Model):
    id            = models.AutoField(primary_key=True, db_column='ID')
    utilisateur   = models.ForeignKey(Utilisateur, on_delete=models.PROTECT, db_column='UTILISATEUR_ID')
    contrat       = models.ForeignKey(Contrat, on_delete=models.SET_NULL, null=True, blank=True, db_column='CONTRAT_ID')
    sinistre      = models.ForeignKey(Sinistre, on_delete=models.SET_NULL, null=True, blank=True, db_column='SINISTRE_ID')
    vehicule      = models.ForeignKey(Vehicule, on_delete=models.SET_NULL, null=True, blank=True, db_column='VEHICULE_ID')
    type_document = models.CharField(max_length=50, db_column='TYPE_DOCUMENT')
    nom_fichier   = models.CharField(max_length=255, db_column='NOM_FICHIER')
    url_fichier   = models.CharField(max_length=500, db_column='URL_FICHIER')
    taille_ko     = models.IntegerField(null=True, blank=True, db_column='TAILLE_KO')
    date_upload   = models.DateTimeField(auto_now_add=True, db_column='DATE_UPLOAD')
    statut        = models.CharField(max_length=20, default='VALIDE', db_column='STATUT')

    class Meta:
        db_table = 'DOCUMENTS'
        managed  = False

    def __str__(self):
        return f"{self.type_document} - {self.nom_fichier}"


class Notification(models.Model):
    id           = models.AutoField(primary_key=True, db_column='ID')
    utilisateur  = models.ForeignKey(Utilisateur, on_delete=models.CASCADE, db_column='UTILISATEUR_ID')
    titre        = models.CharField(max_length=200, db_column='TITRE')
    message      = models.TextField(db_column='MESSAGE')
    type_notif   = models.CharField(max_length=30, default='INFO', db_column='TYPE_NOTIF')
    lu           = models.IntegerField(default=0, db_column='LU')
    date_envoi   = models.DateTimeField(auto_now_add=True, db_column='DATE_ENVOI')
    date_lecture = models.DateTimeField(null=True, blank=True, db_column='DATE_LECTURE')
    lien_action  = models.CharField(max_length=500, null=True, blank=True, db_column='LIEN_ACTION')

    class Meta:
        db_table = 'NOTIFICATIONS'
        managed  = False

    def __str__(self):
        return f"{self.titre} -> {self.utilisateur}"