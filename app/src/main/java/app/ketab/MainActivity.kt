package app.ketab
import android.app.Activity
import android.content.Intent
import android.graphics.*
import android.graphics.pdf.PdfRenderer
import android.net.Uri
import android.os.Bundle
import android.view.View
import android.view.WindowManager
import android.widget.*
import com.chaquo.python.Python
import java.io.File
import kotlin.concurrent.thread

interface Listener { fun onPage(n: Int) }

class MainActivity : Activity() {
    private lateinit var status: TextView
    private lateinit var text: EditText
    private lateinit var open: Button
    private var pending: File? = null
    private val out get() = File(filesDir, "out")

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(32, 32, 32, 32); fitsSystemWindows = true }
        open = button("Open PDF or image") {
            startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                .setType("*/*").putExtra(Intent.EXTRA_MIME_TYPES, arrayOf("application/pdf", "image/*")), 1)
        }
        status = TextView(this).apply { text = "Works fully offline" }
        text = EditText(this).apply { textDirection = View.TEXT_DIRECTION_FIRST_STRONG; gravity = android.view.Gravity.TOP }
        val row = LinearLayout(this)
        for ((label, name) in listOf("Save TXT" to "book.txt", "Word" to "book.docx", "EPUB" to "book.epub"))
            row.addView(button(label) { save(name) }, LinearLayout.LayoutParams(0, -2, 1f))
        root.addView(open); root.addView(status)
        root.addView(text, LinearLayout.LayoutParams(-1, 0, 1f)); root.addView(row)
        setContentView(root)
    }

    private fun button(label: String, action: () -> Unit) = Button(this).apply { text = label; setOnClickListener { action() } }

    private fun save(name: String) {
        val f = File(out, name)
        if (name == "book.txt") { out.mkdirs(); f.writeText(text.text.toString()) }
        if (!f.exists()) { status.text = "Run OCR first"; return }
        pending = f
        startActivityForResult(Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
            .setType("application/octet-stream").putExtra(Intent.EXTRA_TITLE, name), 2)
    }

    override fun onActivityResult(code: Int, result: Int, data: Intent?) {
        val uri = data?.data ?: return
        if (result != RESULT_OK) return
        if (code == 1) run(uri)
        else pending?.let { f -> contentResolver.openOutputStream(uri)!!.use { o -> f.inputStream().use { it.copyTo(o) } } }
    }

    private fun run(uri: Uri) {
        open.isEnabled = false
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        thread {
            try {
                show("Preparing pages…")
                val work = File(cacheDir, "pages").apply { deleteRecursively(); mkdirs() }
                out.deleteRecursively()
                val pages = render(uri, work)
                val models = unpackModels()
                val listener = object : Listener { override fun onPage(n: Int) = show("Read page $n of ${pages.size}") }
                show("Loading models…")
                val result = Python.getInstance().getModule("engine")
                    .callAttr("ocr", pages.toTypedArray(), out.path, models.path, listener).toString()
                runOnUiThread { text.setText(result); status.text = "Done: ${pages.size} pages" }
            } catch (e: Throwable) {
                show("Error: ${e.message}")
            } finally {
                runOnUiThread { open.isEnabled = true; window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON) }
            }
        }
    }

    private fun show(s: String) = runOnUiThread { status.text = s }

    private fun render(uri: Uri, dir: File): List<String> {
        if (contentResolver.getType(uri) != "application/pdf") {
            val f = File(dir, "0001.img")
            contentResolver.openInputStream(uri)!!.use { i -> f.outputStream().use { i.copyTo(it) } }
            return listOf(f.path)
        }
        contentResolver.openFileDescriptor(uri, "r")!!.use { fd ->
            PdfRenderer(fd).use { pdf ->
                return (0 until pdf.pageCount).map { n ->
                    pdf.openPage(n).use { p ->
                        val scale = 2200f / maxOf(p.width, p.height)
                        val bmp = Bitmap.createBitmap((p.width * scale).toInt(), (p.height * scale).toInt(), Bitmap.Config.ARGB_8888)
                        bmp.eraseColor(Color.WHITE)
                        p.render(bmp, null, null, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY)
                        val f = File(dir, "%04d.png".format(n + 1))
                        f.outputStream().use { bmp.compress(Bitmap.CompressFormat.PNG, 100, it) }
                        bmp.recycle()
                        f.path
                    }
                }
            }
        }
    }

    private fun unpackModels(): File {
        val root = File(filesDir, "models")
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
        return root
    }
}
