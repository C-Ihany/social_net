"""Test de compatibilité : les pages principales s'affichent-elles correctement dans les trois
moteurs de navigateur (Chrome, Safari, Firefox) et sur téléphone, tablette et ordinateur ?

    venv/bin/python -m playwright install chromium webkit firefox      # une seule fois
    venv/bin/python scripts/test_compatibilite.py --base http://127.0.0.1:8770 \\
        --email demo@test.mg --password demo1234 [--shots dossier]

Pour chaque page, moteur et taille d'écran, le script vérifie : la page répond (pas d'erreur 4xx
ou 5xx), aucune erreur JavaScript, et rien ne dépasse de l'écran en largeur. Il se termine en
erreur s'il trouve un défaut. --shots enregistre une capture de chaque écran.
"""
import argparse
import pathlib

from playwright.sync_api import sync_playwright

SIZES = {'telephone': (390, 844), 'tablette': (820, 1180), 'ordinateur': (1440, 900)}
PUBLIC = ['/', '/login/', '/register/', '/legal/cgu/']
MEMBER = ['/feed/', '/chat/', '/notif/journal/', '/notif/preferences/', '/groups/', '/groups/pages/',
          '/groups/evenements/', '/bazar/', '/bazar/boutiques/', '/resto/', '/tourisme/', '/sante/',
          '/live/', '/feed/add-post/', '/account/mes-donnees/']
# Messages de console sans rapport avec la page (extensions, service worker en HTTP local)
VERBOSE = False
IGNORED = ('ServiceWorker', 'service worker', 'Notification', 'favicon')


def check(page, base, path, problems, label, shots):
    print(f'  {label} {path}', flush=True) if VERBOSE else None
    errors = []
    listener = lambda exc: errors.append(str(exc)[:160])
    page.on('pageerror', listener)
    try:
        response = page.goto(base + path, wait_until='domcontentloaded', timeout=45000)
        page.wait_for_timeout(900)
        status = response.status if response else 0
        overflow = page.evaluate('document.documentElement.scrollWidth - window.innerWidth')
    except Exception as exc:  # noqa: BLE001 - page qui ne charge pas : c'est un défaut à rapporter
        problems.append(f'{label} {path} : ne charge pas ({str(exc)[:80]})')
        page.remove_listener('pageerror', listener)
        return
    page.remove_listener('pageerror', listener)
    errors = [e for e in errors if not any(word in e for word in IGNORED)]
    if status >= 400:
        problems.append(f'{label} {path} : réponse {status}')
    if overflow > 1:
        problems.append(f'{label} {path} : dépasse de {overflow}px en largeur')
    for error in errors:
        problems.append(f'{label} {path} : erreur JavaScript — {error}')
    if shots:
        name = f"{label.replace(' ', '_')}{path.replace('/', '_').replace('?', '_')}.png"
        page.screenshot(path=str(shots / name))


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--base', default='http://127.0.0.1:8770')
    parser.add_argument('--email')
    parser.add_argument('--password')
    parser.add_argument('--engines', default='chromium,webkit,firefox')
    parser.add_argument('--shots')
    parser.add_argument('--verbose', action='store_true')
    args = parser.parse_args()
    global VERBOSE
    VERBOSE = args.verbose
    shots = pathlib.Path(args.shots) if args.shots else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)

    problems, checked, skipped = [], 0, []
    with sync_playwright() as play:
        for engine in args.engines.split(','):
            try:
                browser = getattr(play, engine).launch()
            except Exception as exc:  # noqa: BLE001 - moteur absent ou qui ne démarre pas sur ce poste
                skipped.append(engine)
                print(f'{engine} : ne démarre pas sur ce poste, non testé ({str(exc).splitlines()[0][:80]})')
                continue
            for size, (width, height) in SIZES.items():
                label = f'{engine} {size}'
                # (service worker coupé : sous WebKit piloté, son installation annule les navigations)
                context = browser.new_context(viewport={'width': width, 'height': height},
                                              service_workers='block')
                page = context.new_page()
                for path in PUBLIC:
                    check(page, args.base, path, problems, label, shots)
                    checked += 1
                if args.email:
                    page.goto(args.base + '/login/')
                    page.fill('input[name=email]', args.email)
                    page.fill('input[name=password]', args.password)
                    page.click('button[type=submit]')
                    page.wait_for_load_state('domcontentloaded')
                    for path in MEMBER:
                        check(page, args.base, path, problems, label, shots)
                        checked += 1
                context.close()
            browser.close()

    print(f'{checked} écrans vérifiés, {len(problems)} défaut(s).')
    for line in problems:
        print(' -', line)
    if skipped:
        print('Moteur(s) non testé(s) :', ', '.join(skipped))
    raise SystemExit(1 if problems else 0)


if __name__ == '__main__':
    main()
