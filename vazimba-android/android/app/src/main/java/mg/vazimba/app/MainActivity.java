package mg.vazimba.app;

import android.os.Bundle;
import android.webkit.WebSettings;
import com.getcapacitor.BridgeActivity;

public class MainActivity extends BridgeActivity {

    @Override
    public void onCreate(Bundle savedInstanceState) {
        /* Enregistrer le plugin audio AVANT super.onCreate() */
        registerPlugin(VzbAudioPlugin.class);
        registerPlugin(VzbFilesPlugin.class);
        super.onCreate(savedInstanceState);

        /* Lecture des fichiers choisis (galerie / caméra) par la page :
           sans ces deux réglages, FileReader et createImageBitmap échouent
           dans la WebView et l'aperçu d'une story restait noir. La page
           chargée est https://www.vazimba.io, pas un fichier local. */
        if (this.bridge != null && this.bridge.getWebView() != null) {
            WebSettings s = this.bridge.getWebView().getSettings();
            s.setAllowFileAccess(true);
            s.setAllowContentAccess(true);
        }
    }

    /* Bouton Retour : géré par le module App de Capacitor. La page (templates/base.html,
       écouteur « backButton ») ferme d'abord le calque ouvert, puis revient en arrière,
       puis propose de quitter ; sans écouteur, Capacitor revient simplement en arrière. */
}
