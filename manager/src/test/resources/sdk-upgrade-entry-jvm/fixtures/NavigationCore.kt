package top.yukonga.miuix.kmp.nav.core
interface NavKey
class NavBackStack : ArrayList<NavKey>()
fun <T: NavKey> rememberNavBackStack(vararg routes: T): NavBackStack = NavBackStack().apply { addAll(routes) }
