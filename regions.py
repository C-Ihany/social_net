"""
regions.py — Où se trouve un membre, une annonce, un groupe, un restaurant.

Vazimba s'adresse à tout le monde : une seule liste de pays, le monde entier,
par ordre alphabétique (code ISO à deux lettres, en minuscules), sans pays ni
région mis en avant.

Codes historiques : d'anciens comptes, annonces et restaurants portent un code
de région (`analamanga`…) ou le code `diaspora` (« Autre pays »). Ils restent
valides et s'affichent correctement, mais ne sont plus proposés dans les listes
(sauf sur la fiche qui en porte déjà un : voir `region_choices_for`).

Importé par account, post, group, bazar, resto et tourisme pour « Près de chez moi ».
"""

ALL_LABEL = "Tous les pays"

# ── Pays (fusionnés et triés plus bas dans COUNTRIES) ───────────────────────
_COUNTRIES_A = [
    ('za', 'Afrique du Sud'),
    ('dz', 'Algérie'),
    ('ao', 'Angola'),
    ('bj', 'Bénin'),
    ('bw', 'Botswana'),
    ('bf', 'Burkina Faso'),
    ('bi', 'Burundi'),
    ('cm', 'Cameroun'),
    ('cv', 'Cap-Vert'),
    ('km', 'Comores'),
    ('cg', 'Congo-Brazzaville'),
    ('cd', 'Congo-Kinshasa (RDC)'),
    ('ci', "Côte d'Ivoire"),
    ('dj', 'Djibouti'),
    ('eg', 'Égypte'),
    ('er', 'Érythrée'),
    ('sz', 'Eswatini'),
    ('et', 'Éthiopie'),
    ('ga', 'Gabon'),
    ('gm', 'Gambie'),
    ('gh', 'Ghana'),
    ('gn', 'Guinée'),
    ('gw', 'Guinée-Bissau'),
    ('gq', 'Guinée équatoriale'),
    ('ke', 'Kenya'),
    ('ls', 'Lesotho'),
    ('lr', 'Liberia'),
    ('ly', 'Libye'),
    ('mg', 'Madagascar'),
    ('mw', 'Malawi'),
    ('ml', 'Mali'),
    ('ma', 'Maroc'),
    ('mu', 'Maurice'),
    ('mr', 'Mauritanie'),
    ('mz', 'Mozambique'),
    ('na', 'Namibie'),
    ('ne', 'Niger'),
    ('ng', 'Nigeria'),
    ('ug', 'Ouganda'),
    ('cf', 'République centrafricaine'),
    ('rw', 'Rwanda'),
    ('st', 'Sao Tomé-et-Principe'),
    ('sn', 'Sénégal'),
    ('sc', 'Seychelles'),
    ('sl', 'Sierra Leone'),
    ('so', 'Somalie'),
    ('sd', 'Soudan'),
    ('ss', 'Soudan du Sud'),
    ('tz', 'Tanzanie'),
    ('td', 'Tchad'),
    ('tg', 'Togo'),
    ('tn', 'Tunisie'),
    ('zm', 'Zambie'),
    ('zw', 'Zimbabwe'),
]

# ── Codes de région historiques (déjà en base, plus proposés) ───────────────
LEGACY_REGIONS = [
    ('analamanga',        'Analamanga · Antananarivo'),
    ('vakinankaratra',    'Vakinankaratra · Antsirabe'),
    ('itasy',             'Itasy · Miarinarivo'),
    ('bongolava',         'Bongolava · Tsiroanomandidy'),
    ('haute_matsiatra',   'Haute Matsiatra · Fianarantsoa'),
    ('amoron_i_mania',    "Amoron'i Mania · Ambositra"),
    ('vatovavy',          'Vatovavy · Mananjary'),
    ('fitovinany',        'Fitovinany · Manakara'),
    ('ihorombe',          'Ihorombe · Ihosy'),
    ('atsimo_atsinanana', 'Atsimo-Atsinanana · Farafangana'),
    ('atsinanana',        'Atsinanana · Toamasina'),
    ('analanjirofo',      'Analanjirofo · Fenoarivo Atsinanana'),
    ('alaotra_mangoro',   'Alaotra-Mangoro · Ambatondrazaka'),
    ('boeny',             'Boeny · Mahajanga'),
    ('sofia',             'Sofia · Antsohihy'),
    ('betsiboka',         'Betsiboka · Maevatanana'),
    ('melaky',            'Melaky · Maintirano'),
    ('atsimo_andrefana',  'Atsimo-Andrefana · Toliara'),
    ('androy',            'Androy · Ambovombe'),
    ('anosy',             'Anosy · Tolagnaro'),
    ('menabe',            'Menabe · Morondava'),
    ('diana',             'Diana · Antsiranana'),
    ('sava',              'Sava · Sambava'),
]

_COUNTRIES_B = [
    ('af', 'Afghanistan'), ('al', 'Albanie'), ('de', 'Allemagne'), ('ad', 'Andorre'), ('ai', 'Anguilla'),
    ('ag', 'Antigua-et-Barbuda'), ('sa', 'Arabie saoudite'), ('ar', 'Argentine'), ('am', 'Arménie'),
    ('aw', 'Aruba'), ('au', 'Australie'), ('at', 'Autriche'), ('az', 'Azerbaïdjan'), ('bs', 'Bahamas'),
    ('bh', 'Bahreïn'), ('bd', 'Bangladesh'), ('bb', 'Barbade'), ('be', 'Belgique'), ('bz', 'Belize'),
    ('bm', 'Bermudes'), ('bt', 'Bhoutan'), ('by', 'Biélorussie'), ('bo', 'Bolivie'),
    ('ba', 'Bosnie-Herzégovine'), ('br', 'Brésil'), ('bn', 'Brunei'), ('bg', 'Bulgarie'), ('kh', 'Cambodge'),
    ('ca', 'Canada'), ('cl', 'Chili'), ('cn', 'Chine'), ('cy', 'Chypre'), ('co', 'Colombie'),
    ('kp', 'Corée du Nord'), ('kr', 'Corée du Sud'), ('cr', 'Costa Rica'), ('hr', 'Croatie'), ('cu', 'Cuba'),
    ('cw', 'Curaçao'), ('dk', 'Danemark'), ('dm', 'Dominique'), ('ae', 'Émirats arabes unis'),
    ('ec', 'Équateur'), ('es', 'Espagne'), ('ee', 'Estonie'), ('us', 'États-Unis'), ('fj', 'Fidji'),
    ('fi', 'Finlande'), ('fr', 'France'), ('ge', 'Géorgie'), ('gi', 'Gibraltar'), ('gr', 'Grèce'),
    ('gd', 'Grenade'), ('gl', 'Groenland'), ('gp', 'Guadeloupe'), ('gt', 'Guatemala'), ('gy', 'Guyana'),
    ('gf', 'Guyane française'), ('ht', 'Haïti'), ('hn', 'Honduras'), ('hk', 'Hong Kong'), ('hu', 'Hongrie'),
    ('in', 'Inde'), ('id', 'Indonésie'), ('iq', 'Irak'), ('ir', 'Iran'), ('ie', 'Irlande'), ('is', 'Islande'),
    ('il', 'Israël'), ('it', 'Italie'), ('jm', 'Jamaïque'), ('jp', 'Japon'), ('jo', 'Jordanie'),
    ('kz', 'Kazakhstan'), ('kg', 'Kirghizistan'), ('kw', 'Koweït'), ('re', 'La Réunion'), ('la', 'Laos'),
    ('lv', 'Lettonie'), ('lb', 'Liban'), ('li', 'Liechtenstein'), ('lt', 'Lituanie'), ('lu', 'Luxembourg'),
    ('mo', 'Macao'), ('mk', 'Macédoine du Nord'), ('my', 'Malaisie'), ('mv', 'Maldives'), ('mt', 'Malte'),
    ('mq', 'Martinique'), ('yt', 'Mayotte'), ('mx', 'Mexique'), ('md', 'Moldavie'), ('mc', 'Monaco'),
    ('mn', 'Mongolie'), ('me', 'Monténégro'), ('mm', 'Myanmar'), ('np', 'Népal'), ('ni', 'Nicaragua'),
    ('no', 'Norvège'), ('nc', 'Nouvelle-Calédonie'), ('nz', 'Nouvelle-Zélande'), ('om', 'Oman'),
    ('uz', 'Ouzbékistan'), ('pk', 'Pakistan'), ('ps', 'Palestine'), ('pa', 'Panama'),
    ('pg', 'Papouasie-Nouvelle-Guinée'), ('py', 'Paraguay'), ('nl', 'Pays-Bas'), ('pe', 'Pérou'),
    ('ph', 'Philippines'), ('pl', 'Pologne'), ('pf', 'Polynésie française'), ('pr', 'Porto Rico'),
    ('pt', 'Portugal'), ('qa', 'Qatar'), ('do', 'République dominicaine'), ('cz', 'République tchèque'),
    ('ro', 'Roumanie'), ('gb', 'Royaume-Uni'), ('ru', 'Russie'), ('kn', 'Saint-Christophe-et-Niévès'),
    ('sm', 'Saint-Marin'), ('pm', 'Saint-Pierre-et-Miquelon'), ('vc', 'Saint-Vincent-et-les-Grenadines'),
    ('lc', 'Sainte-Lucie'), ('sv', 'Salvador'), ('ws', 'Samoa'), ('rs', 'Serbie'), ('sg', 'Singapour'),
    ('sk', 'Slovaquie'), ('si', 'Slovénie'), ('lk', 'Sri Lanka'), ('se', 'Suède'), ('ch', 'Suisse'),
    ('sr', 'Suriname'), ('sy', 'Syrie'), ('tj', 'Tadjikistan'), ('tw', 'Taïwan'), ('th', 'Thaïlande'),
    ('tl', 'Timor oriental'), ('to', 'Tonga'), ('tt', 'Trinité-et-Tobago'), ('tm', 'Turkménistan'),
    ('tr', 'Turquie'), ('ua', 'Ukraine'), ('uy', 'Uruguay'), ('vu', 'Vanuatu'), ('va', 'Vatican'),
    ('ve', 'Venezuela'), ('vn', 'Viêt Nam'), ('wf', 'Wallis-et-Futuna'), ('ye', 'Yémen'),
]
def _sort_key(item):
    import unicodedata
    return unicodedata.normalize('NFD', item[1]).encode('ascii', 'ignore').decode().lower()


# Tous les pays, ordre alphabétique (accents ignorés)
COUNTRIES = sorted(_COUNTRIES_A + _COUNTRIES_B, key=_sort_key)
COUNTRY_LABELS = dict(COUNTRIES)
_COUNTRY_CODES = set(COUNTRY_LABELS)
_LEGACY_CODES = {code for code, _ in LEGACY_REGIONS}
_LEGACY_COUNTRY = 'mg'                    # pays des codes de région historiques
OTHER = ('diaspora', 'Autre pays')        # code historique, gardé tel quel en base

# Liste proposée dans les formulaires et les filtres : valeur vide, puis les pays.
REGION_SELECT = [('', ALL_LABEL)] + COUNTRIES

# Tous les codes valides (validation des modèles, libellés) : pays + codes historiques.
REGION_CHOICES = (
    REGION_SELECT
    + [(code, label.split(' · ')[0]) for code, label in LEGACY_REGIONS]
    + [OTHER]
)

# Libellé court (onglet « près de chez moi », pastille)
REGION_SHORT = dict(REGION_CHOICES[1:])

# Dictionnaire code → libellé (pour les gabarits et les vues)
REGION_LABELS = dict(REGION_CHOICES[1:])      # sans la valeur vide : un lieu non renseigné n'a pas de libellé

# Juste les codes valides (sans la valeur vide)
REGION_CODES = [code for code, _ in REGION_CHOICES if code]


def region_choices_for(current='', empty_label=None):
    """Choix d'un <select> de lieu : les pays, plus le code historique que porte
    déjà la fiche (pour ne pas le perdre à l'enregistrement)."""
    choices = [('', empty_label if empty_label is not None else ALL_LABEL)] + COUNTRIES
    if current and current not in _COUNTRY_CODES and current in REGION_LABELS:
        choices.append((current, REGION_LABELS[current]))
    return choices


def apply_region_choices(form, field='region'):
    """Pose la liste des pays sur le champ « lieu » d'un formulaire (à appeler dans
    __init__) ; le code historique de la fiche, s'il y en a un, reste proposé."""
    f = form.fields.get(field)
    if f is None:
        return
    current = ((form.data.get(field) if form.is_bound else None)
               or getattr(getattr(form, 'instance', None), field, '') or form.initial.get(field) or '')
    choices = region_choices_for(current)
    if hasattr(f, 'choices'):
        f.choices = choices
    f.widget.choices = choices


def country_of(region):
    """Le pays (code ISO minuscule) d'un code de lieu : 'sn' → 'sn',
    code de région historique → son pays, « autre pays » ou vide → ''."""
    if region in _COUNTRY_CODES:
        return region
    if region in _LEGACY_CODES:
        return _LEGACY_COUNTRY
    return ''


def _codes_of_country(country):
    """Tous les codes de lieu qui désignent ce pays (le pays et ses codes historiques)."""
    if country == _LEGACY_COUNTRY:
        return [country] + sorted(_LEGACY_CODES)
    return [country] if country else []


def filter_codes(region):
    """Codes à chercher quand on filtre par ce lieu : un pays ramène aussi les
    fiches qui portent l'un de ses codes de région historiques."""
    return _codes_of_country(region) if region in _COUNTRY_CODES else [region]


# ════════════════════════════════════════════════════════════════════════════
# Devise
# ════════════════════════════════════════════════════════════════════════════
# Devise : code ISO → (symbole affiché après le montant, nom)
CURRENCIES = {
    'XOF': ('FCFA', 'Franc CFA (UEMOA)'),
    'XAF': ('FCFA', 'Franc CFA (CEMAC)'),
    'MGA': ('Ar', 'Ariary'),
    'ZAR': ('R', 'Rand'),
    'DZD': ('DA', 'Dinar algérien'),
    'AOA': ('Kz', 'Kwanza'),
    'BWP': ('P', 'Pula'),
    'BIF': ('FBu', 'Franc burundais'),
    'CVE': ('Esc', 'Escudo cap-verdien'),
    'KMF': ('FC', 'Franc comorien'),
    'CDF': ('FC', 'Franc congolais'),
    'DJF': ('Fdj', 'Franc de Djibouti'),
    'EGP': ('E£', 'Livre égyptienne'),
    'ERN': ('Nfk', 'Nakfa'),
    'SZL': ('E', 'Lilangeni'),
    'ETB': ('Br', 'Birr'),
    'GMD': ('D', 'Dalasi'),
    'GHS': ('GH₵', 'Cedi'),
    'GNF': ('FG', 'Franc guinéen'),
    'KES': ('KSh', 'Shilling kényan'),
    'LSL': ('L', 'Loti'),
    'LRD': ('L$', 'Dollar libérien'),
    'LYD': ('LD', 'Dinar libyen'),
    'MWK': ('MK', 'Kwacha malawien'),
    'MAD': ('DH', 'Dirham marocain'),
    'MUR': ('Rs', 'Roupie mauricienne'),
    'MRU': ('UM', 'Ouguiya'),
    'MZN': ('MT', 'Metical'),
    'NAD': ('N$', 'Dollar namibien'),
    'NGN': ('₦', 'Naira'),
    'UGX': ('USh', 'Shilling ougandais'),
    'RWF': ('FRw', 'Franc rwandais'),
    'STN': ('Db', 'Dobra'),
    'SCR': ('SR', 'Roupie seychelloise'),
    'SLE': ('Le', 'Leone'),
    'SOS': ('Sh', 'Shilling somalien'),
    'SDG': ('SDG', 'Livre soudanaise'),
    'SSP': ('SSP', 'Livre sud-soudanaise'),
    'TZS': ('TSh', 'Shilling tanzanien'),
    'TND': ('DT', 'Dinar tunisien'),
    'ZMW': ('ZK', 'Kwacha zambien'),
    'ZWG': ('ZiG', 'Zimbabwe Gold'),
    'EUR': ('€', 'Euro'),
    'USD': ('$', 'Dollar américain'),
    'GBP': ('£', 'Livre sterling'),
    'CAD': ('CA$', 'Dollar canadien'),
    'CHF': ('CHF', 'Franc suisse'),
    'AUD': ('A$', 'Dollar australien'),
    'NZD': ('NZ$', 'Dollar néo-zélandais'),
    'JPY': ('¥', 'Yen'),
    'CNY': ('CN¥', 'Yuan'),
    'INR': ('₹', 'Roupie indienne'),
    'BRL': ('R$', 'Real'),
    'MXN': ('MX$', 'Peso mexicain'),
    'ARS': ('AR$', 'Peso argentin'),
    'TRY': ('₺', 'Livre turque'),
    'AED': ('AED', 'Dirham des Émirats'),
    'SAR': ('SAR', 'Riyal saoudien'),
    'QAR': ('QAR', 'Riyal qatarien'),
    'ILS': ('₪', 'Shekel'),
    'RUB': ('₽', 'Rouble'),
    'UAH': ('₴', 'Hryvnia'),
    'PLN': ('zł', 'Zloty'),
    'CZK': ('Kč', 'Couronne tchèque'),
    'HUF': ('Ft', 'Forint'),
    'RON': ('lei', 'Leu roumain'),
    'SEK': ('kr', 'Couronne suédoise'),
    'NOK': ('kr', 'Couronne norvégienne'),
    'DKK': ('kr', 'Couronne danoise'),
    'KRW': ('₩', 'Won'),
    'SGD': ('S$', 'Dollar de Singapour'),
    'HKD': ('HK$', 'Dollar de Hong Kong'),
    'IDR': ('Rp', 'Roupie indonésienne'),
    'MYR': ('RM', 'Ringgit'),
    'THB': ('฿', 'Baht'),
    'VND': ('₫', 'Dong'),
    'PHP': ('₱', 'Peso philippin'),
    'PKR': ('PKR', 'Roupie pakistanaise'),
    'BDT': ('৳', 'Taka'),
    'COP': ('COL$', 'Peso colombien'),
    'CLP': ('CLP$', 'Peso chilien'),
    'PEN': ('S/', 'Sol'),
    'XPF': ('F CFP', 'Franc Pacifique'),
}

COUNTRY_CURRENCY = {
    'bj': 'XOF', 'bf': 'XOF', 'ci': 'XOF', 'gw': 'XOF', 'ml': 'XOF', 'ne': 'XOF', 'sn': 'XOF', 'tg': 'XOF',
    'cm': 'XAF', 'cf': 'XAF', 'td': 'XAF', 'cg': 'XAF', 'gq': 'XAF', 'ga': 'XAF',
    'mg': 'MGA', 'za': 'ZAR', 'dz': 'DZD', 'ao': 'AOA', 'bw': 'BWP', 'bi': 'BIF', 'cv': 'CVE', 'km': 'KMF',
    'cd': 'CDF', 'dj': 'DJF', 'eg': 'EGP', 'er': 'ERN', 'sz': 'SZL', 'et': 'ETB', 'gm': 'GMD', 'gh': 'GHS',
    'gn': 'GNF', 'ke': 'KES', 'ls': 'LSL', 'lr': 'LRD', 'ly': 'LYD', 'mw': 'MWK', 'ma': 'MAD', 'mu': 'MUR',
    'mr': 'MRU', 'mz': 'MZN', 'na': 'NAD', 'ng': 'NGN', 'ug': 'UGX', 'rw': 'RWF', 'st': 'STN', 'sc': 'SCR',
    'sl': 'SLE', 'so': 'SOS', 'sd': 'SDG', 'ss': 'SSP', 'tz': 'TZS', 'tn': 'TND', 'zm': 'ZMW', 'zw': 'ZWG',
}
_EURO = ('de', 'ad', 'at', 'be', 'cy', 'hr', 'es', 'ee', 'fi', 'fr', 'gr', 'ie', 'it', 'lv', 'lt', 'lu', 'mt',
         'mc', 'me', 'nl', 'pt', 'sm', 'sk', 'si', 'va', 're', 'yt', 'gp', 'mq', 'gf', 'pm', 'bg')
COUNTRY_CURRENCY.update({code: 'EUR' for code in _EURO})
COUNTRY_CURRENCY.update({
    'us': 'USD', 'pr': 'USD', 'ec': 'USD', 'sv': 'USD', 'pa': 'USD', 'tl': 'USD',
    'gb': 'GBP', 'gi': 'GBP', 'ca': 'CAD', 'ch': 'CHF', 'li': 'CHF',
    'au': 'AUD', 'nz': 'NZD', 'jp': 'JPY', 'cn': 'CNY', 'in': 'INR', 'br': 'BRL', 'mx': 'MXN', 'ar': 'ARS',
    'tr': 'TRY', 'ae': 'AED', 'sa': 'SAR', 'qa': 'QAR', 'il': 'ILS', 'ru': 'RUB', 'ua': 'UAH', 'pl': 'PLN',
    'cz': 'CZK', 'hu': 'HUF', 'ro': 'RON', 'se': 'SEK', 'no': 'NOK', 'dk': 'DKK', 'gl': 'DKK', 'kr': 'KRW',
    'sg': 'SGD', 'hk': 'HKD', 'id': 'IDR', 'my': 'MYR', 'th': 'THB', 'vn': 'VND', 'ph': 'PHP', 'pk': 'PKR',
    'bd': 'BDT', 'co': 'COP', 'cl': 'CLP', 'pe': 'PEN', 'nc': 'XPF', 'pf': 'XPF', 'wf': 'XPF',
})

DEFAULT_CURRENCY = 'MGA'     # devise des fiches créées avant le champ « devise » (ne pas changer : valeur en base)
WORLD_FALLBACK_CURRENCY = 'USD'   # pays sans devise répertoriée ci-dessus
OTHER_CURRENCY = 'EUR'            # code historique « autre pays »

# Pour un <select> : « FCFA — Franc CFA (UEMOA) »
CURRENCY_CHOICES = [(code, f'{symbol} — {name}') for code, (symbol, name) in CURRENCIES.items()]


def currency_for_region(region, origin_country=''):
    """Devise proposée par défaut (modifiable dans le formulaire) : celle du pays
    où l'on vit ; sans lieu renseigné, celle du pays d'origine, sinon la devise
    historique."""
    country = country_of(region)
    if country:
        return COUNTRY_CURRENCY.get(country, WORLD_FALLBACK_CURRENCY)
    if region == OTHER[0]:
        return OTHER_CURRENCY
    if origin_country:
        return COUNTRY_CURRENCY.get(origin_country, WORLD_FALLBACK_CURRENCY)
    return DEFAULT_CURRENCY


def currency_for_user(user):
    """Devise par défaut d'un membre (voir currency_for_region)."""
    if not getattr(user, 'is_authenticated', False):
        return DEFAULT_CURRENCY
    return currency_for_region(getattr(user, 'region', '') or '', getattr(user, 'origin_country', '') or '')


def currency_symbol(code):
    return CURRENCIES.get(code or DEFAULT_CURRENCY, (code or '', ''))[0]


def format_money(value, currency=DEFAULT_CURRENCY):
    """« 12 500 FCFA » : montant entier, milliers séparés par une espace fine
    insécable, symbole de la devise après. Chaîne vide si la valeur est illisible."""
    try:
        amount = int(round(float(value)))
    except (TypeError, ValueError):
        return ''
    return f'{amount:,}'.replace(',', ' ') + ' ' + currency_symbol(currency)


def nearby_q(user, region_field='region', author_field='author'):
    """Filtre « près de chez moi » pour un contenu qui porte un code de lieu
    (`region_field`) et un auteur (`author_field`, ou None s'il n'y en a pas).

    La même règle pour tout le monde :
    - le contenu du pays où l'on vit (ou de sa seule région, pour un code historique) ;
    - si l'on a indiqué un pays d'origine différent : aussi le contenu de ce pays
      et celui des membres de même origine, où qu'ils vivent ;
    - rien de renseigné : None (pas de filtre possible).
    """
    from django.db.models import Q
    region = getattr(user, 'region', '') or ''
    origin = getattr(user, 'origin_country', '') or ''
    q = None
    if region in _COUNTRY_CODES:
        q = Q(**{f'{region_field}__in': _codes_of_country(region)})
    elif region in _LEGACY_CODES:
        q = Q(**{region_field: region})
    if origin and origin != country_of(region):
        q_origin = Q(**{f'{region_field}__in': _codes_of_country(origin)})
        if author_field:
            q_origin |= Q(**{f'{author_field}__origin_country': origin})
        q = q_origin if q is None else (q | q_origin)
    if q is None and region:
        q = Q(**{region_field: region})
    return q


def nearby_label(user):
    """Libellé court de l'onglet « près de chez moi » pour ce membre."""
    region = getattr(user, 'region', '') or ''
    origin = getattr(user, 'origin_country', '') or ''
    if region and region != OTHER[0]:
        return REGION_SHORT.get(region, '')
    if origin:
        return COUNTRY_LABELS.get(origin, '')
    return REGION_SHORT.get(region, '')
