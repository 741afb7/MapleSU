package androidx.activity
import android.content.Intent
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
open class ComponentActivity {
 val scope = CoroutineScope(SupervisorJob() + Dispatchers.Unconfined)
 val activities = mutableListOf<Intent>()
 var finished = false
 fun startActivity(intent: Intent) { activities += intent }
 fun finish() { finished = true }
}
