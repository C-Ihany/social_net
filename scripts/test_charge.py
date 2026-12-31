"""Test de charge : combien de visiteurs en même temps le site tient-il, et en combien de temps
répond chaque page ?

    venv/bin/python scripts/test_charge.py --base http://127.0.0.1:8770 \\
        --email demo@test.mg --password demo1234 --users 20 --seconds 30

À lancer contre un serveur LOCAL ou de préproduction, jamais contre le site en ligne : c'est
un flot de requêtes volontairement dense. Sans --email, seules les pages publiques sont visitées.
Chaque « visiteur » est un fil qui se connecte puis enchaîne les pages pendant la durée donnée.
Résultat : par page, le nombre de requêtes, les erreurs, le temps médian, le 95e centile et le
plus long ; puis le débit total (requêtes par seconde).
"""
import argparse
import re
import statistics
import threading
import time
from collections import defaultdict

import httpx

PUBLIC = ['/', '/login/', '/legal/cgu/', '/bazar/', '/bazar/boutiques/', '/resto/', '/tourisme/',
          '/sante/', '/groups/pages/', '/groups/evenements/']
MEMBER = ['/feed/', '/feed/?tab=foryou', '/notif/journal/', '/notif/counts/', '/chat/', '/groups/',
          '/bazar/', '/bazar/boutiques/', '/resto/', '/sante/', '/groups/evenements/', '/live/']


def sign_in(base, email, password):
    """Une seule connexion (la page de connexion est limitée en nombre d'essais) : les
    visiteurs partagent ensuite la même session."""
    with httpx.Client(base_url=base, follow_redirects=True, timeout=30) as client:
        page = client.get('/login/')
        token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page.text)
        client.post('/login/', data={'email': email, 'password': password,
                                     'csrfmiddlewaretoken': token.group(1) if token else ''},
                    headers={'Referer': base + '/login/'})
        if 'sessionid' not in client.cookies:
            raise SystemExit('Connexion refusée : vérifiez --email et --password.')
        return dict(client.cookies)


def visitor(base, cookies, pages, stop_at, results, lock):
    with httpx.Client(base_url=base, follow_redirects=False, timeout=30, cookies=cookies) as client:
        index = 0
        while time.monotonic() < stop_at:
            path = pages[index % len(pages)]
            index += 1
            started = time.perf_counter()
            try:
                status = client.get(path).status_code
                if status in (301, 302) and cookies:
                    status = 599        # un membre connecté ne doit pas être renvoyé ailleurs
            except httpx.HTTPError:
                status = 0
            elapsed = (time.perf_counter() - started) * 1000
            with lock:
                results[path].append((status, elapsed))


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--base', default='http://127.0.0.1:8770')
    parser.add_argument('--email')
    parser.add_argument('--password')
    parser.add_argument('--users', type=int, default=20)
    parser.add_argument('--seconds', type=int, default=30)
    args = parser.parse_args()
    if 'vazimba.io' in args.base:
        parser.error("pas de test de charge contre le site en ligne")

    pages = MEMBER if args.email else PUBLIC
    results, lock = defaultdict(list), threading.Lock()
    cookies = sign_in(args.base, args.email, args.password) if args.email else None
    stop_at = time.monotonic() + args.seconds
    threads = [threading.Thread(target=visitor, daemon=True,
                                args=(args.base, cookies, pages, stop_at, results, lock))
               for _ in range(args.users)]
    started = time.monotonic()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    duration = time.monotonic() - started

    total = errors = 0
    print(f"{args.users} visiteurs pendant {args.seconds} s — {'connectés' if args.email else 'non connectés'}\n")
    print(f"{'page':32} {'req.':>6} {'err.':>5} {'médian':>8} {'95 %':>8} {'max':>8}")
    for path in pages:
        rows = results.get(path, [])
        if not rows:
            continue
        times = sorted(t for _s, t in rows)
        bad = sum(1 for s, _t in rows if s == 0 or s >= 500)
        total += len(rows)
        errors += bad
        p95 = times[min(len(times) - 1, int(len(times) * 0.95))]
        print(f"{path:32} {len(rows):>6} {bad:>5} {statistics.median(times):>6.0f}ms {p95:>6.0f}ms {times[-1]:>6.0f}ms")
    print(f"\nTotal : {total} requêtes, {errors} erreur(s), {total / duration:.1f} requêtes/s")
    raise SystemExit(1 if errors else 0)


if __name__ == '__main__':
    main()
