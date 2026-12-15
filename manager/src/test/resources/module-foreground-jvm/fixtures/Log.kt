package android.util
object Log {
    fun i(tag: String, text: String) = 0
    fun w(tag: String, text: String) = 0
    fun w(tag: String, text: String, error: Throwable) = 0
}
