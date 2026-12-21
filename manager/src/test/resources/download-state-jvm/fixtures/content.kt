package android.content

open class Context
class Intent(context: Context, target: Class<*>) {
    var action: String? = null
    fun putExtra(name: String, value: Any?) = this
}
