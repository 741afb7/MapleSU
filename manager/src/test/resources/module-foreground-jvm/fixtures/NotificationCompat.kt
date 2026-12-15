package androidx.core.app
import android.app.Notification
import android.content.Context
object NotificationCompat {
    class Builder(context: Context, channel: String) {
        fun setSmallIcon(id: Int) = this
        fun setContentTitle(text: String) = this
        fun setContentText(text: String) = this
        fun setOngoing(value: Boolean) = this
        fun build() = Notification()
    }
}
