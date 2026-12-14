import UIKit
import UserNotifications
import Capacitor
import WebKit

/// Écran principal : la page Vazimba dans la vue web de Capacitor.
class MainViewController: CAPBridgeViewController {
    override func capacitorDidLoad() {
        super.capacitorDidLoad()
        // Pas de bouton « retour » sur iPhone : on revient en glissant depuis le bord gauche,
        // comme dans Safari et dans toutes les applications.
        webView?.allowsBackForwardNavigationGestures = true

        // Capacitor affiche l'écran « Pas de connexion » à la moindre erreur de chargement,
        // y compris quand un chargement est simplement interrompu par le suivant.
        if let handler = webView?.navigationDelegate as? (NSObject & WKNavigationDelegate) {
            navigationFilter.target = handler
            webView?.navigationDelegate = navigationFilter
        }
    }

    private let navigationFilter = NavigationFilter()
}

/// Se place devant le délégué de navigation de Capacitor et lui transmet tout, sauf les
/// chargements interrompus (retour pendant qu'une page ou une vidéo charge encore, lien ouvert
/// ailleurs…) : ce ne sont pas des pannes de réseau, l'écran « Pas de connexion » n'a pas à
/// s'afficher. Les vraies erreurs (pas de réseau, serveur injoignable) lui parviennent toujours.
final class NavigationFilter: NSObject, WKNavigationDelegate {
    weak var target: (NSObject & WKNavigationDelegate)?

    override func responds(to aSelector: Selector!) -> Bool {
        super.responds(to: aSelector) || (target?.responds(to: aSelector) ?? false)
    }

    override func forwardingTarget(for aSelector: Selector!) -> Any? { target }

    private func isInterruption(_ error: Error) -> Bool {
        let error = error as NSError
        if error.domain == NSURLErrorDomain { return error.code == NSURLErrorCancelled }
        // 102 : chargement interrompu ; 204 : contenu pris en charge par le lecteur (vidéo, son).
        if error.domain == "WebKitErrorDomain" { return error.code == 102 || error.code == 204 }
        return false
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        if isInterruption(error) {
            NSLog("Vazimba : chargement interrompu, ignoré (%@)", error.localizedDescription)
            return
        }
        target?.webView?(webView, didFail: navigation, withError: error)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if isInterruption(error) {
            NSLog("Vazimba : chargement interrompu, ignoré (%@)", error.localizedDescription)
            return
        }
        target?.webView?(webView, didFailProvisionalNavigation: navigation, withError: error)
    }
}

/// Cadre de l'application : la page occupe l'écran sous la barre d'état (heure, batterie).
/// La bande de la barre d'état prend la couleur du site (balise « theme-color », claire ou
/// sombre selon le thème choisi) et son texte reste lisible dessus.
class RootViewController: UIViewController {
    let main = MainViewController()
    private var themeObservation: NSKeyValueObservation?
    private var barStyle: UIStatusBarStyle = .default

    override var preferredStatusBarStyle: UIStatusBarStyle { barStyle }

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .systemBackground

        addChild(main)
        main.view.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(main.view)
        NSLayoutConstraint.activate([
            main.view.topAnchor.constraint(equalTo: view.safeAreaLayoutGuide.topAnchor),
            main.view.bottomAnchor.constraint(equalTo: view.bottomAnchor),      // le bas est géré par la page (env(safe-area-inset-bottom))
            main.view.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            main.view.trailingAnchor.constraint(equalTo: view.trailingAnchor)
        ])
        main.didMove(toParent: self)

        themeObservation = main.webView?.observe(\.themeColor, options: [.initial, .new]) { [weak self] webView, _ in
            DispatchQueue.main.async { self?.applyTheme(webView.themeColor) }
        }
    }

    private func applyTheme(_ color: UIColor?) {
        let background = color ?? .systemBackground
        view.backgroundColor = background
        var red: CGFloat = 0, green: CGFloat = 0, blue: CGFloat = 0, alpha: CGFloat = 0
        background.resolvedColor(with: traitCollection).getRed(&red, green: &green, blue: &blue, alpha: &alpha)
        let luminance = 0.299 * red + 0.587 * green + 0.114 * blue
        barStyle = luminance < 0.5 ? .lightContent : .darkContent
        setNeedsStatusBarAppearanceUpdate()
    }
}

class SceneDelegate: UIResponder, UIWindowSceneDelegate {
    var window: UIWindow?

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options connectionOptions: UIScene.ConnectionOptions) {
        guard let windowScene = scene as? UIWindowScene else { return }

        window = UIWindow(windowScene: windowScene)
        window?.rootViewController = RootViewController()
        window?.makeKeyAndVisible()

        SceneDelegateProxy.shared.scene(scene, willConnectTo: session, options: connectionOptions)
    }

    func sceneDidBecomeActive(_ scene: UIScene) {
        // L'application est ouverte : la pastille rouge de l'icône n'a plus lieu d'être.
        if #available(iOS 16.0, *) {
            UNUserNotificationCenter.current().setBadgeCount(0, withCompletionHandler: nil)
        } else {
            UIApplication.shared.applicationIconBadgeNumber = 0
        }
    }

    func scene(_ scene: UIScene, openURLContexts URLContexts: Set<UIOpenURLContext>) {
        SceneDelegateProxy.shared.scene(scene, openURLContexts: URLContexts)
    }

    func scene(_ scene: UIScene, continue userActivity: NSUserActivity) {
        SceneDelegateProxy.shared.scene(scene, continue: userActivity)
    }
}
