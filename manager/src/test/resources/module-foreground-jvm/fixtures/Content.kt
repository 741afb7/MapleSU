package android.content
import android.app.Activity
import android.app.Application
import android.app.NotificationManager
open class Context {
    open val applicationContext: Context get() = Boundary.application
    fun getString(id: Int): String = "resource:$id"
    fun <T> getSystemService(type: Class<T>): T = type.cast(NotificationManager())
}
class Intent(val context: Context, val target: Class<*>) {
    private val extras = mutableMapOf<String, Long>()
    fun putExtra(name: String, value: Long): Intent = apply { extras[name] = value }
    fun getLongExtra(name: String, default: Long): Long = extras[name] ?: default
}
object Boundary {
    val application = Application()
    var intent: Intent? = null
    var service: android.app.Service? = null
    var submissions = 0
    var rejected = false
    fun start(intent: Intent) {
        if (rejected) throw android.app.ForegroundServiceStartNotAllowedException()
        submissions++; this.intent = intent
        service?.requireForeground()
    }
}
