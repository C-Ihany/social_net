# Vazimba pour iPhone — du projet à l'App Store

L'application iPhone est dans ce dossier (`vazimba-ios/`). Comme l'application Android, c'est une
coquille native (Capacitor 8) qui affiche `https://www.vazimba.io` : une mise à jour du site est
visible tout de suite dans l'application, sans repasser par l'App Store.

Ce qui est natif dans l'application :

| Fonction | Où |
|---|---|
| Notifications push Apple (APNs), pastille sur l'icône, ouverture de la bonne page au toucher | `ios/App/App/AppDelegate.swift`, `static/js/vz-native.js`, `notification/apns.py` |
| Retour en glissant depuis le bord gauche | `MainViewController` dans `ios/App/App/SceneDelegate.swift` |
| Barre d'état (heure, batterie) aux couleurs du thème clair / sombre du site | `RootViewController` dans `SceneDelegate.swift` |
| Tirer vers le bas pour rafraîchir | `static/js/vz-core.js` |
| Appareil photo, micro, photos, position (appels, stories, messages vocaux, livraison) | autorisations dans `ios/App/App/Info.plist` |
| Page « Pas de connexion » avec bouton Réessayer | `www/offline.html` |
| Icône et écran de lancement | `ios/App/App/Assets.xcassets` |

> **État au 2026-12-07.** Le projet a été généré et vérifié sans Xcode (ce Mac n'a que les outils en
> ligne de commande) : syntaxe Swift, fichiers de projet et code serveur sont contrôlés, mais
> l'application n'a **pas encore été compilée ni lancée**. La première ouverture dans Xcode (étape 2)
> est donc le vrai premier test ; s'il y a une erreur de compilation, elle se corrige à ce moment-là.

---

## 1. Compte développeur Apple

1. S'inscrire sur <https://developer.apple.com/programs/enroll/> (99 USD par an).
   - *Particulier* : validé en 24–48 h ; le nom du vendeur affiché sur l'App Store sera votre nom.
   - *Organisation* : il faut un numéro D-U-N-S (gratuit, quelques jours à quelques semaines) ; le nom
     affiché sera celui de la structure.
2. Activer la validation en deux étapes sur l'identifiant Apple (obligatoire).

## 2. Installer Xcode et lancer l'application

1. Installer **Xcode** depuis le Mac App Store (environ 12 Go), l'ouvrir une fois et accepter
   l'installation de la plateforme iOS.
2. Dans le Terminal : `sudo xcode-select -s /Applications/Xcode.app`
3. `scripts/build-ios.sh` — met le projet à jour et l'ouvre dans Xcode.
4. Dans Xcode : *Settings → Accounts* → ajouter l'identifiant Apple du compte développeur.
5. Cliquer sur le projet **App** (colonne de gauche) → cible **App** → onglet **Signing & Capabilities** :
   - *Team* : choisir votre équipe ; laisser « Automatically manage signing » coché ;
   - *Bundle Identifier* : `com.vazimba.io` (le même que sur Android ; à ne plus changer après la
     première publication) ;
   - la capacité **Push Notifications** doit apparaître dans la liste. Si elle manque :
     *+ Capability → Push Notifications*.
6. Choisir un simulateur (ou brancher un iPhone) et cliquer sur ▶.

À vérifier lors de ce premier lancement : connexion, fil, publication d'une photo, message, story,
appel, retour en glissant, thème sombre, rotation en paysage sur une vidéo.
(Les notifications push ne fonctionnent que sur un vrai iPhone, pas dans le simulateur.)

## 3. Notifications push : la clé Apple à donner au serveur

1. <https://developer.apple.com/account/resources/authkeys/list> → **+** → nom « Vazimba APNs » →
   cocher **Apple Push Notifications service (APNs)** → *Continue* → *Register* → **Download**.
   Le fichier `AuthKey_XXXXXXXXXX.p8` ne se télécharge qu'une fois : le ranger dans
   `~/Documents/vazimba-sauvegardes/` (jamais dans le dépôt).
2. Noter le **Key ID** (10 caractères, sur la page de la clé) et le **Team ID** (10 caractères,
   page *Membership*).
3. Sur Railway, service `social_net`, ajouter les variables :

   | Variable | Valeur |
   |---|---|
   | `APNS_KEY_ID` | le Key ID |
   | `APNS_TEAM_ID` | le Team ID |
   | `APNS_AUTH_KEY` | le contenu du fichier `.p8`, encodé en base64 : `base64 -i AuthKey_XXXXXXXXXX.p8 \| tr -d '\n'` |
   | `APNS_TOPIC` | `com.vazimba.io` (valeur par défaut, inutile si l'identifiant n'a pas changé) |

Tant que ces variables sont vides, le serveur n'envoie rien vers les iPhone (le reste fonctionne).
Les appareils enregistrés se voient dans l'admin : *Notification → Appareils (application)*.

## 4. Fiche App Store Connect

Sur <https://appstoreconnect.apple.com> → *Apps* → **+** → *Nouvelle app* : plateforme iOS, nom
« Vazimba », langue principale Français, identifiant de lot `com.vazimba.io`, SKU `vazimba-ios`.

- **Textes** : voir `APP_STORE_LISTING.md` (nom, sous-titre, description, mots-clés).
- **Captures d'écran** : obligatoires en 6,9" (1320 × 2868 px ou 1290 × 2796 px). Les prendre dans le
  simulateur, sur le plus grand iPhone proposé (modèle « Pro Max », ⌘S). Ne montrer ni Android ni Google Play.
- **Confidentialité** : URL de la politique `https://www.vazimba.io/legal/confidentialite/` ; dans
  « Confidentialité de l'app », déclarer les données collectées : coordonnées (e-mail, téléphone),
  contenu utilisateur (photos, vidéos, messages, publications), identifiants (identifiant de compte,
  jeton d'appareil pour les notifications), position approximative si renseignée, données d'usage.
  Répondre « non » au suivi publicitaire (aucun traceur tiers).
- **Classification par âge** : répondre au questionnaire ; déclarer le contenu généré par les
  utilisateurs et la messagerie.
- **Chiffrement (export compliance)** : l'application utilise HTTPS et les conversations secrètes
  chiffrées de bout en bout (algorithmes standards). Répondre au questionnaire d'App Store Connect en
  conséquence ; pour une distribution en France, Apple peut demander une déclaration — suivre ce
  qu'indique le formulaire. (C'est pourquoi la clé `ITSAppUsesNonExemptEncryption` n'est pas posée
  d'office dans `Info.plist` : la réponse vous appartient.)
- **Informations pour la vérification** : fournir un **compte de démonstration** (e-mail + mot de
  passe) qui a déjà des amis, des publications et une conversation ; préciser dans les notes où se
  trouvent le signalement (menu ⋯ d'une publication, d'un commentaire, d'un profil), le blocage
  (menu ⋯ d'un profil) et la suppression de compte (Paramètres → Supprimer mon compte).

## 5. Envoyer une version

1. Dans Xcode, cible **App** → *General* : `Version` (ex. 1.0) et `Build` (1, 2, 3… à augmenter à
   chaque envoi).
2. `scripts/build-ios.sh archive` (ou, dans Xcode : destination « Any iOS Device », puis
   *Product → Archive*).
3. *Window → Organizer* → l'archive → **Distribute App** → *App Store Connect* → *Upload*.
4. Dix à trente minutes plus tard, le build apparaît dans App Store Connect → **TestFlight** :
   l'installer sur un iPhone avec l'app TestFlight et tout retester, notifications comprises.
5. Onglet *Distribution* → choisir le build → **Soumettre pour vérification** (24–48 h en général).

## 6. Ce qu'Apple vérifie de près

- **4.2 « Fonctionnalité minimale »** : Apple refuse les applications qui ne sont « qu'un site web
  emballé ». C'est le risque principal de ce projet. Ce qui joue pour nous : notifications push
  natives, gestes natifs, appareil photo / micro / appels, page hors ligne, pas de barre d'adresse ni
  de lien vers un navigateur pour les fonctions principales. Un refus sur ce motif reste possible ; la
  réponse habituelle est d'ajouter des fonctions natives (partage iOS natif, appels entrants avec
  CallKit — voir « Suite possible »).
- **1.2 Contenu généré par les utilisateurs** : conditions d'utilisation acceptées à l'inscription,
  signalement, blocage, modération — tout existe déjà sur le site.
- **5.1.1(v) Suppression de compte dans l'application** : existe (`/account/supprimer/`).
- **2.3.10 Autres plateformes** : dans l'application iPhone, le site masque le badge Google Play, le
  lien « Appli Android » et les mentions Google Play de la page de confidentialité.
- **4.8 Sign in with Apple** : non requis (aucune connexion par Google, Facebook, etc.).
- **3.1.1 Achats intégrés** : rien de numérique n'est vendu (Bazar et Resto = biens et services
  physiques, autorisés hors achat intégré).

## 7. Suite possible (non fait)

- **Appels entrants écran verrouillé** : aujourd'hui un appel arrive comme une notification
  classique. Pour une vraie sonnerie plein écran, il faut PushKit + CallKit (code natif).
- **Liens universels** : ouvrir l'application depuis un lien `vazimba.io` reçu par message
  (fichier `apple-app-site-association` à servir par le site, avec le Team ID).
- **Partage natif** depuis Photos vers Vazimba (extension de partage).
- **Application Android** : elle n'a pas de notifications push non plus (la WebView Android n'a pas
  le Web Push) ; le même mécanisme (`DeviceToken` + Firebase) peut la servir.

## Mettre le projet à jour

- Après une mise à jour de Capacitor (`npm update` dans `vazimba-ios/`) : `scripts/build-ios.sh sync`.
- Fichiers modifiés à la main, à ne pas écraser : `Info.plist`, `App.entitlements`,
  `AppDelegate.swift`, `SceneDelegate.swift`, `Assets.xcassets`, `www/offline.html`.
- Ne jamais committer de clé `.p8`, de certificat `.p12` ni de profil `.mobileprovision`
  (ils sont dans `.gitignore`).
