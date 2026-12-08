package com.dopagate.app.domain.repository

import com.dopagate.app.domain.model.ActiveLease
import com.dopagate.app.domain.model.ActivityTier
import com.dopagate.app.domain.model.LearningCard
import com.dopagate.app.domain.model.TargetRule
import com.dopagate.app.domain.model.WalletSummary

interface DopaGateRepository {
    suspend fun loginAndSync(serverUrl: String, username: String, password: String): Result<WalletSummary>
    suspend fun syncWithServer(): Result<WalletSummary>
    suspend fun getWalletSummary(): WalletSummary
    suspend fun getNextSprintCards(limit: Int = 5): List<LearningCard>
    suspend fun getTiers(): List<ActivityTier>
    suspend fun getAndroidRules(): List<TargetRule>
    suspend fun getActiveLeaseForPackage(packageName: String): ActiveLease?
    suspend fun recordCardAnswer(card: LearningCard, rating: Int, isCorrect: Boolean, responseMs: Long): WalletSummary
    suspend fun flagCardAsSlop(cardId: Long)
    suspend fun unlockPackage(packageName: String, passType: String = "burst"): Result<ActiveLease>
}
