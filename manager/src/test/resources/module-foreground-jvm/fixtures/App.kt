package android.app
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.os.IBinder
open class Activity
open class Application : Context() {
    override val applicationContext: Context get() = this
    var callback: ActivityLifecycleCallbacks? = null
    fun registerActivityLifecycleCallbacks(callback: ActivityLifecycleCallbacks) { this.callback = callback }
    interface ActivityLifecycleCallbacks {
        fun onActivityPostResumed(activity: Activity)
        fun onActivityCreated(activity: Activity, state: Bundle?)
        fun onActivityStarted(activity: Activity)
        fun onActivityResumed(activity: Activity)
        fun onActivityPaused(activity: Activity)
        fun onActivityStopped(activity: Activity)
        fun onActivitySaveInstanceState(activity: Activity, state: Bundle)
        fun onActivityDestroyed(activity: Activity)
    }
}
class ForegroundServiceStartNotAllowedException : IllegalStateException()
class Notification
class NotificationChannel(val id: String, val title: String, val importance: Int)
class NotificationManager {
    fun createNotificationChannel(channel: NotificationChannel) = Unit
    companion object { const val IMPORTANCE_LOW = 2 }
}
open class Service : Context() {
    @Volatile var foreground = false
    @Volatile var required = true
    @Volatile var stopping = false
    @Volatile var promotions = 0
    @Volatile var foregroundType = 0
    @Volatile var stops = 0
    open fun onBind(intent: Intent?): IBinder? = null
    open fun onCreate() = Unit
    open fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int = START_NOT_STICKY
    open fun onDestroy() = Unit
    @Synchronized fun requireForeground() { if (!foreground) required = true }
    @Synchronized fun startForeground(id: Int, notification: Notification) { promotions++; required = false; foreground = true }
    fun startForeground(id: Int, notification: Notification, type: Int) { startForeground(id, notification); foregroundType = type }
    @Synchronized fun stopForeground(flags: Int) { foreground = false }
    @Synchronized fun stopSelf() { stops++; stopping = true }
    fun stopSelf(startId: Int) = stopSelf()
    companion object { const val START_NOT_STICKY = 2; const val STOP_FOREGROUND_REMOVE = 1 }
}
