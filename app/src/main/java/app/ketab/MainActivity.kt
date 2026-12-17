package app.ketab
import android.app.Activity
import android.content.Intent
import android.graphics.*
import android.graphics.pdf.PdfRenderer
import android.net.Uri
import android.os.Bundle
import android.os.ParcelFileDescriptor
import android.provider.OpenableColumns
import android.view.WindowManager
import android.webkit.*
import com.chaquo.python.Python
import org.json.JSONObject
import java.io.File
import kotlin.concurrent.thread

class MainActivity : Activity() {
    private lateinit var web: WebView
    private var pdf: PdfRenderer? = null
    private var image: Uri? = null
    @Volatile private var cancel = false
    @Volatile private var busy = false
    private var export = "" to ""

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        web = WebView(this).apply {
            fitsSystemWindows = true
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            addJavascriptInterface(Bridge(), "Android")
            webChromeClient = WebChromeClient()
            webViewClient = object : WebViewClient() {
                override fun shouldInterceptRequest(v: WebView, r: WebResourceRequest): WebResourceResponse? {
                    val p = r.url.path ?: return null
                    if (r.url.host != "app.local") return null
                    return if (p.startsWith("/page/")) WebResourceResponse("image/png", null, render(p.substring(6).toInt(), 1400).inputStream())
                    else WebResourceResponse("text/html", "utf-8", assets.open("ui.html"))
                }
            }
            loadUrl("https://app.local/")
        }
        setContentView(web)
    }

    @Synchronized private fun render(n: Int, side: Int): File {
        val f = File(cacheDir, "page.$n.$side.png")
        if (f.exists()) return f
        val bmp = pdf?.openPage(n)?.use { p ->
            val s = side.toFloat() / maxOf(p.width, p.height)
            Bitmap.createBitmap((p.width * s).toInt(), (p.height * s).toInt(), Bitmap.Config.ARGB_8888).also {
                it.eraseColor(Color.WHITE)
                p.render(it, null, null, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY)
            }
        } ?: ImageDecoder.decodeBitmap(ImageDecoder.createSource(contentResolver, image!!))
        f.outputStream().use { bmp.compress(Bitmap.CompressFormat.PNG, 100, it) }
        return f
    }

    private fun js(fn: String, vararg args: Any) = runOnUiThread {
        web.evaluateJavascript("$fn(${args.joinToString { if (it is String) JSONObject.quote(it) else it.toString() }})", null)
    }

    inner class Bridge {
        @JavascriptInterface fun pick() {
            if (busy) return
            startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT).setType("*/*")
                .putExtra(Intent.EXTRA_MIME_TYPES, arrayOf("application/pdf", "image/*")), 1)
        }
        @JavascriptInterface fun cancel() { cancel = true }
        @JavascriptInterface fun save(name: String, text: String) {
            export = name to text
            startActivityForResult(Intent(Intent.ACTION_CREATE_DOCUMENT).setType("application/octet-stream")
                .putExtra(Intent.EXTRA_TITLE, name), 2)
        }
        /** job: {pages:[..], boxes:[odd, even], mode, ltr, enhance} */
        @JavascriptInterface fun start(job: String) {
            if (busy) return
            busy = true; cancel = false
            runOnUiThread { window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON) }
            thread {
                try {
                    val o = JSONObject(job)
                    val pages = o.getJSONArray("pages")
                    js("status", "Loading models…", 0, pages.length())
                    val models = unpackModels().path
                    val engine = Python.getInstance().getModule("engine")
                    for (k in 0 until pages.length()) {
                        if (cancel) break
                        val n = pages.getInt(k)
                        o.put("box", o.getJSONArray("boxes").getJSONObject(n % 2))
                        val res = engine.callAttr("process", render(n, 2200).path, models, o.toString()).toString()
                        js("result", n, res)
                        js("status", "Page ${n + 1} done", k + 1, pages.length())
                    }
                    js("finished", "")
                } catch (e: Throwable) {
                    js("finished", "Error: ${e.message}")
                } finally {
                    busy = false
                    runOnUiThread { window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON) }
                }
            }
        }
    }

    override fun onActivityResult(code: Int, result: Int, data: Intent?) {
        val uri = data?.data ?: return
        if (result != RESULT_OK) return
        try {
            if (code == 2) {
                val (name, text) = export
                val f = File(cacheDir, name)
                if (name.endsWith(".docx")) Python.getInstance().getModule("engine").callAttr("docx", text, f.path)
                else f.writeText(text)
                contentResolver.openOutputStream(uri, "wt")!!.use { o -> f.inputStream().use { it.copyTo(o) } }
                return
            }
            var name = "document"; var size = 0L
            contentResolver.query(uri, null, null, null, null)?.use {
                if (it.moveToFirst()) {
                    name = it.getString(it.getColumnIndexOrThrow(OpenableColumns.DISPLAY_NAME))
                    size = it.getLong(it.getColumnIndexOrThrow(OpenableColumns.SIZE))
                }
            }
            synchronized(this) {
                pdf?.close(); pdf = null; image = null
                cacheDir.listFiles()?.filter { it.name.startsWith("page.") }?.forEach { it.delete() }
                if (contentResolver.getType(uri) == "application/pdf") {
                    val copy = File(cacheDir, "doc.pdf")
                    contentResolver.openInputStream(uri)!!.use { i -> copy.outputStream().use { i.copyTo(it) } }
                    pdf = PdfRenderer(ParcelFileDescriptor.open(copy, ParcelFileDescriptor.MODE_READ_ONLY))
                } else image = uri
            }
            js("opened", name, pdf?.pageCount ?: 1, "$name:$size")
        } catch (e: Exception) {
            js("finished", "Error: ${e.message}")
        }
    }

    private fun unpackModels(): File {
        fun copy(path: String) {
            val children = assets.list(path)!!
            if (children.isNotEmpty()) { children.forEach { copy("$path/$it") }; return }
            val f = File(filesDir, path)
            if (f.exists()) return
            f.parentFile!!.mkdirs()
            val tmp = File(f.path + ".tmp")
            assets.open(path).use { i -> tmp.outputStream().use { i.copyTo(it) } }
            tmp.renameTo(f)
        }
        copy("models")
        return File(filesDir, "models")
    }
}
