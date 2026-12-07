#!/bin/bash
# Prépare (et, si demandé, archive) l'application iPhone Vazimba sur ce Mac.
#
# Prérequis :
#   - Xcode installé depuis le Mac App Store, ouvert une première fois (il installe
#     la plateforme iOS), puis :  sudo xcode-select -s /Applications/Xcode.app
#   - Node (celui de ~/Documents/outils-android convient : il est repris ici s'il existe)
#   - Un compte Apple Developer, choisi dans Xcode (cible App → Signing & Capabilities → Team)
#
# Usage :  scripts/build-ios.sh            → met le projet à jour et l'ouvre dans Xcode
#          scripts/build-ios.sh sync       → met seulement le projet à jour
#          scripts/build-ios.sh archive    → crée l'archive (.xcarchive) à envoyer à l'App Store
#                                            (Xcode → Window → Organizer → Distribute App)
# Détails et publication : vazimba-ios/GUIDE_APP_STORE.md
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
TOOLS="$HOME/Documents/outils-android"
[ -d "$TOOLS/node/bin" ] && export PATH="$TOOLS/node/bin:$PATH"
command -v npx >/dev/null || { echo "Node introuvable : installez Node 22 ou les outils de ~/Documents/outils-android"; exit 1; }

cd "$HERE/vazimba-ios"
[ -d node_modules ] || npm install --no-audit --no-fund
npx cap sync ios

MODE="${1:-open}"
[ "$MODE" = "sync" ] && { echo "✔ Projet à jour : vazimba-ios/ios/App/App.xcodeproj"; exit 0; }

if ! xcodebuild -version >/dev/null 2>&1; then
    echo "Xcode n'est pas installé (ou pas sélectionné)."
    echo "  1. Installez Xcode depuis le Mac App Store et ouvrez-le une fois."
    echo "  2. sudo xcode-select -s /Applications/Xcode.app"
    exit 1
fi

if [ "$MODE" = "archive" ]; then
    VER=$(grep -m1 'MARKETING_VERSION' ios/App/App.xcodeproj/project.pbxproj | sed -E 's/.*= ([^;]+);/\1/')
    BUILD=$(grep -m1 'CURRENT_PROJECT_VERSION' ios/App/App.xcodeproj/project.pbxproj | sed -E 's/.*= ([^;]+);/\1/')
    DEST="$HOME/Documents/vazimba-sauvegardes/builds"
    mkdir -p "$DEST"
    ARCHIVE="$DEST/vazimba-ios-$VER-$BUILD.xcarchive"
    xcodebuild -project ios/App/App.xcodeproj -scheme App -configuration Release \
        -destination 'generic/platform=iOS' -archivePath "$ARCHIVE" \
        -allowProvisioningUpdates archive
    echo "✔ Archive prête : $ARCHIVE  (version $VER, build $BUILD)"
    echo "  Ouvrez-la (double-clic) : Xcode → Organizer → Distribute App → App Store Connect."
    exit 0
fi

open ios/App/App.xcodeproj
echo "✔ Projet ouvert dans Xcode. Choisissez un iPhone (ou un simulateur) puis ▶."
