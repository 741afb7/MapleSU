package androidx.compose.runtime
@Target(AnnotationTarget.FUNCTION, AnnotationTarget.TYPE)
annotation class Composable
class StaticCompositionLocal<T>(val default: () -> T) { val current: T get() = default() }
fun <T> staticCompositionLocalOf(default: () -> T) = StaticCompositionLocal(default)
@Composable fun <T> remember(key: Any?, calculation: () -> T): T = calculation()
