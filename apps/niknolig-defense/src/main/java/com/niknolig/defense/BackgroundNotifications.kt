package com.niknolig.defense

import android.app.ActivityManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import org.niknolig.devicelink.ActivityEntry
import org.niknolig.devicelink.ChatMessage

/** What a background synchronisation found that the user has not been told about yet. */
internal data class NotificationPlan(
    val security: List<ActivityEntry>,
    val activity: List<ActivityEntry>,
    val messages: List<ChatMessage>,
    /** Newest event time seen, announced or not; the next run starts after it. */
    val newestMillis: Long,
)

internal object NotificationPlanner {
    val SECURITY_KINDS = setOf("security_warning", "session_refresh_reuse_detected", "link_revoked")
    val ACTIVITY_KINDS = setOf("link_activated", "pairing_claimed", "grant_received")

    /** Only entries newer than both the last announcement and the user's read mark are announced. */
    fun plan(
        activity: List<ActivityEntry>,
        messages: List<ChatMessage>,
        notifiedUpToMillis: Long,
        readUpToMillis: Long,
    ): NotificationPlan {
        val threshold = maxOf(notifiedUpToMillis, readUpToMillis)
        val freshActivity = activity.filter { it.timeMillis > threshold }
        val freshMessages = messages.filter { !it.outgoing && it.timeMillis > threshold }
        val newest = (activity.map { it.timeMillis } + messages.map { it.timeMillis }).maxOrNull() ?: notifiedUpToMillis
        return NotificationPlan(
            security = freshActivity.filter { it.kind in SECURITY_KINDS },
            activity = freshActivity.filter { it.kind in ACTIVITY_KINDS },
            messages = freshMessages,
            newestMillis = maxOf(newest, notifiedUpToMillis),
        )
    }
}

internal object BackgroundNotifier {
    const val CHANNEL_SECURITY = "security_alerts"
    const val CHANNEL_ACTIVITY = "device_activity"
    private const val ID_SECURITY = 1001
    private const val ID_ACTIVITY = 1002
    private const val ID_MESSAGES = 1003
    private const val ID_LOCAL_SECURITY = 1004

    fun ensureChannels(context: Context) {
        val manager = context.getSystemService(NotificationManager::class.java) ?: return
        manager.createNotificationChannel(
            NotificationChannel(
                CHANNEL_SECURITY,
                context.getString(R.string.channel_security_name),
                NotificationManager.IMPORTANCE_HIGH,
            ).apply { description = context.getString(R.string.channel_security_description) },
        )
        manager.createNotificationChannel(
            NotificationChannel(
                CHANNEL_ACTIVITY,
                context.getString(R.string.channel_activity_name),
                NotificationManager.IMPORTANCE_DEFAULT,
            ).apply { description = context.getString(R.string.channel_activity_description) },
        )
    }

    /** False when the user denied the notification permission (Android 13+) or switched notifications off. */
    fun canNotify(context: Context): Boolean =
        context.getSystemService(NotificationManager::class.java)?.areNotificationsEnabled() == true

    /** The app is visible; the user sees new entries directly and needs no notification. */
    fun isAppInForeground(): Boolean {
        val state = ActivityManager.RunningAppProcessInfo()
        ActivityManager.getMyMemoryState(state)
        return state.importance <= ActivityManager.RunningAppProcessInfo.IMPORTANCE_FOREGROUND
    }

    fun announce(context: Context, plan: NotificationPlan) {
        if (plan.security.isNotEmpty()) {
            val latest = plan.security.maxByOrNull { it.timeMillis }!!
            post(
                context, CHANNEL_SECURITY, ID_SECURITY,
                context.getString(R.string.notif_security_title),
                if (plan.security.size == 1) {
                    listOfNotNull(
                        context.getString(activityKindLabel(latest.kind)),
                        latest.detail?.takeIf { it.isNotBlank() },
                    ).joinToString(": ")
                } else {
                    context.getString(R.string.notif_security_count, plan.security.size)
                },
            )
        }
        if (plan.activity.isNotEmpty()) {
            val latest = plan.activity.maxByOrNull { it.timeMillis }!!
            post(
                context, CHANNEL_ACTIVITY, ID_ACTIVITY,
                context.getString(R.string.notif_activity_title),
                if (plan.activity.size == 1) context.getString(activityKindLabel(latest.kind))
                else context.getString(R.string.notif_activity_count, plan.activity.size),
            )
        }
        if (plan.messages.isNotEmpty()) {
            // Message text is never shown in a notification; Google's push service only wakes the app.
            post(
                context, CHANNEL_ACTIVITY, ID_MESSAGES,
                context.getString(R.string.notif_message_title),
                context.getString(R.string.notif_message_count, plan.messages.size),
            )
        }
    }

    /** Local, on-device security warning; works while the app is closed and needs no network. */
    fun announceLocalFindings(context: Context, messages: List<String>) {
        if (messages.isEmpty()) return
        post(
            context, CHANNEL_SECURITY, ID_LOCAL_SECURITY,
            context.getString(R.string.notif_local_security_title),
            if (messages.size == 1) messages.first()
            else context.getString(R.string.notif_local_security_count, messages.size),
            target = SecurityDashboardActivity::class.java,
        )
    }

    fun cancelAll(context: Context) {
        context.getSystemService(NotificationManager::class.java)?.cancelAll()
    }

    private fun post(
        context: Context,
        channel: String,
        id: Int,
        title: String,
        text: String,
        target: Class<*> = NotificationsActivity::class.java,
    ) {
        if (!canNotify(context)) return
        val manager = context.getSystemService(NotificationManager::class.java) ?: return
        ensureChannels(context)
        val open = PendingIntent.getActivity(
            context, id, Intent(context, target).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        // The lock screen shows only a generic text; details appear after unlocking.
        val publicVersion = Notification.Builder(context, channel)
            .setSmallIcon(R.drawable.ic_stat_notification)
            .setContentTitle(title)
            .setContentText(context.getString(R.string.notif_public_text))
            .build()
        manager.notify(
            id,
            Notification.Builder(context, channel)
                .setSmallIcon(R.drawable.ic_stat_notification)
                .setContentTitle(title)
                .setContentText(text)
                .setStyle(Notification.BigTextStyle().bigText(text))
                .setContentIntent(open)
                .setAutoCancel(true)
                .setOnlyAlertOnce(false)
                .setVisibility(Notification.VISIBILITY_PRIVATE)
                .setPublicVersion(publicVersion)
                .build(),
        )
    }
}
