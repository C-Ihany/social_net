package mg.vazimba.app;

import android.app.DownloadManager;
import android.content.Context;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.webkit.CookieManager;
import android.webkit.MimeTypeMap;
import android.webkit.URLUtil;

import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

/**
 * VzbFilesPlugin — « Enregistrer » une photo ou une vidéo sur le téléphone.
 *
 * La WebView affiche une image au lieu de la télécharger : la page appelle donc
 *   window.Capacitor.Plugins.VzbFiles.download({ url: 'https://…', name: 'vazimba-story-12' })
 * et le gestionnaire de téléchargements d'Android s'en charge (notification à la fin,
 * fichier dans « Téléchargements »). Seules les adresses https sont acceptées.
 */
@CapacitorPlugin(name = "VzbFiles")
public class VzbFilesPlugin extends Plugin {

    @PluginMethod
    public void download(PluginCall call) {
        String url = call.getString("url", "");
        String name = call.getString("name", "vazimba");
        if (url == null || !url.startsWith("https://")) { call.reject("URL refusée"); return; }
        try {
            Uri uri = Uri.parse(url);
            String ext = MimeTypeMap.getFileExtensionFromUrl(url);
            String mime = ext == null || ext.isEmpty() ? null
                    : MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext.toLowerCase());
            String safe = (name == null ? "vazimba" : name).replaceAll("[^A-Za-z0-9._-]", "_");
            String fileName = ext == null || ext.isEmpty()
                    ? URLUtil.guessFileName(url, null, mime) : safe + "." + ext.toLowerCase();

            DownloadManager.Request req = new DownloadManager.Request(uri);
            req.setTitle(fileName);
            if (mime != null) req.setMimeType(mime);
            req.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            String cookies = CookieManager.getInstance().getCookie(url);
            if (cookies != null) req.addRequestHeader("Cookie", cookies);
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                // (Android 10+ : aucun droit de stockage à demander pour « Téléchargements »)
                req.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, fileName);
            } else {
                req.setDestinationInExternalFilesDir(getContext(), Environment.DIRECTORY_DOWNLOADS, fileName);
            }
            DownloadManager dm = (DownloadManager) getContext().getSystemService(Context.DOWNLOAD_SERVICE);
            if (dm == null) { call.reject("Téléchargements indisponibles"); return; }
            dm.enqueue(req);
            call.resolve();
        } catch (Exception e) {
            call.reject("Téléchargement impossible", e);
        }
    }
}
