package com.dopagate.app.service

import android.accessibilityservice.AccessibilityService
import android.content.Intent
import android.view.accessibility.AccessibilityEvent
import com.dopagate.app.MainActivity
import com.dopagate.app.data.local.DopaGateDatabase
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch

/**
 * Intercepts foreground launches of gated apps (e.g. Instagram, TikTok, YouTube)
 * using the local Room cache so gating works even offline without ADB or network.
 */
class AppGateAccessibilityService : AccessibilityService() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var lastInterceptPkg: String? = null
    private var lastInterceptMs: Long = 0L

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        if (event?.eventType != AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED) return
        val pkg = event.packageName?.toString() ?: return
        if (pkg == packageName || pkg.startsWith("com.android.systemui")) return

        val now = System.currentTimeMillis()
        if (pkg == lastInterceptPkg && now - lastInterceptMs < 4000L) return

        scope.launch {
            val dao = DopaGateDatabase.get(applicationContext).dao()
            val rule = dao.findRule(pkg) ?: return@launch
            val lease = dao.getValidLease(pkg, System.currentTimeMillis())
            if (lease == null) {
                lastInterceptPkg = pkg
                lastInterceptMs = System.currentTimeMillis()
                val intent = Intent(applicationContext, MainActivity::class.java).apply {
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
                    putExtra("blocked_package", pkg)
                    putExtra("blocked_label", rule.label)
                }
                startActivity(intent)
            }
        }
    }

    override fun onInterrupt() = Unit
}
