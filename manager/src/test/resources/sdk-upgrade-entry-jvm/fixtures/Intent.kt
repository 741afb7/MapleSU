package android.content
class Intent(val context: Any, val target: Class<*>) {
 var flags = 0
 fun addFlags(value: Int): Intent { flags = flags or value; return this }
 companion object { const val FLAG_ACTIVITY_CLEAR_TOP = 0x04000000; const val FLAG_ACTIVITY_SINGLE_TOP = 0x20000000 }
}
