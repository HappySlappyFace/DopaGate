package com.dopagate.app.service

import android.accessibilityservice.AccessibilityService
import android.content.Intent
import android.view.accessibility.AccessibilityEvent
import com.dopagate.app.MainActivity
import com.dopagate.app.data.local.DopaGateDatabase
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/**
 * Intercepts foreground launches of gated apps (e.g. Instagram, TikTok, YouTube)
 * using the local Room cache so gating works even offline without ADB or network.
 */
class AppGateAccessibilityService : AccessibilityService() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var lastInterceptPkg: String? = null
    private var lastInterceptMs: Long = 0L

    /** App currently in front; the expiry timer only re-gates if the user is still in it. */
    @Volatile private var foregroundPkg: String? = null
    private var expiryJob: Job? = null

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        if (event?.eventType != AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED) return
        val pkg = event.packageName?.toString() ?: return
        // The notification shade overlays the app without leaving it.
        if (pkg.startsWith("com.android.systemui")) return
        foregroundPkg = pkg
        if (pkg == packageName) return

        val now = System.currentTimeMillis()
        if (pkg == lastInterceptPkg && now - lastInterceptMs < 4000L) return

        scope.launch {
            val dao = DopaGateDatabase.get(applicationContext).dao()
            val rule = dao.findRule(pkg) ?: return@launch
            val lease = dao.getValidLease(pkg, System.currentTimeMillis())
            if (lease == null) {
                showGate(pkg, rule.label)
            } else {
                scheduleExpiryGate(pkg, rule.label, lease.expiresAtEpochMs)
            }
        }
    }

    /** Window events only fire on app switches, so an unlock would never end while the user stays put. */
    private fun scheduleExpiryGate(pkg: String, label: String, expiresAtMs: Long) {
        expiryJob?.cancel()
        expiryJob = scope.launch {
            delay((expiresAtMs - System.currentTimeMillis()).coerceAtLeast(0L) + 500L)
            if (foregroundPkg != pkg) return@launch
            val dao = DopaGateDatabase.get(applicationContext).dao()
            val renewed = dao.getValidLease(pkg, System.currentTimeMillis())
            if (renewed != null) {
                scheduleExpiryGate(pkg, label, renewed.expiresAtEpochMs)
            } else {
                showGate(pkg, label)
            }
        }
    }

    private fun showGate(pkg: String, label: String) {
        lastInterceptPkg = pkg
        lastInterceptMs = System.currentTimeMillis()
        val intent = Intent(applicationContext, MainActivity::class.java).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
            putExtra("blocked_package", pkg)
            putExtra("blocked_label", label)
        }
        startActivity(intent)
    }

    override fun onInterrupt() = Unit

    override fun onDestroy() {
        scope.coroutineContext[Job]?.cancel()
        super.onDestroy()
    }
}
