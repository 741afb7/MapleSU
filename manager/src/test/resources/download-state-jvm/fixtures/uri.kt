package android.net

data class Uri private constructor(private val value: String) {
    val scheme: String? get() = value.substringBefore(':', "").ifEmpty { null }
    override fun toString() = value
    companion object { fun parse(value: String) = Uri(value) }
}
