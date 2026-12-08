package com.dopagate.app.domain.model

data class LearningCard(
    val id: Long,
    val deckId: Long,
    val cardType: String,
    val question: String,
    val answer: String,
    val options: List<String>,
    val explanation: String,
    val dueAt: String
)

data class ActivityTier(
    val id: String,
    val name: String,
    val creditsPerMinute: Double,
    val maxUnlockMinutes: Int,
    val passCost: Int?,
    val passMinutes: Int?,
    val interruptFree: Boolean
)

data class TargetRule(
    val pattern: String,
    val platform: String,
    val tierId: String,
    val label: String
)

data class ActiveLease(
    val targetPattern: String,
    val tierId: String,
    val expiresAtEpochMs: Long,
    val interruptFree: Boolean
)

data class WalletSummary(
    val credits: Double,
    val streakCount: Int,
    val pendingSyncCount: Int
)
