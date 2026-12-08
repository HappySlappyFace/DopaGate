package com.dopagate.app.ui.mvi

import com.dopagate.app.domain.model.ActivityTier
import com.dopagate.app.domain.model.LearningCard

data class DopaGateUiState(
    val credits: Double = 0.0,
    val streakCount: Int = 0,
    val pendingSyncCount: Int = 0,
    val tiers: List<ActivityTier> = emptyList(),
    val sprintCards: List<LearningCard> = emptyList(),
    val currentCardIndex: Int = 0,
    val answerRevealed: Boolean = false,
    val whyExpanded: Boolean = false,
    val blockedPackage: String? = null,
    val blockedLabel: String? = null,
    val statusMessage: String? = null,
    val isSyncing: Boolean = false
)

sealed class DopaGateIntent {
    data object LoadDashboard : DopaGateIntent()
    data class LoginAndSync(val serverUrl: String, val username: String, val password: String) : DopaGateIntent()
    data object SyncNow : DopaGateIntent()
    data object StartSprint : DopaGateIntent()
    data object RevealAnswer : DopaGateIntent()
    data object ToggleWhy : DopaGateIntent()
    data class AnswerCard(val rating: Int, val isCorrect: Boolean) : DopaGateIntent()
    data object FlagSlop : DopaGateIntent()
    data class SetBlockedTarget(val packageName: String?, val label: String?) : DopaGateIntent()
    data class UnlockTarget(val packageName: String, val passType: String = "burst") : DopaGateIntent()
}
