package com.dopagate.app.data.repository

import android.content.Context
import com.dopagate.app.data.local.CardEntity
import com.dopagate.app.data.local.DopaGateDatabase
import com.dopagate.app.data.local.LeaseEntity
import com.dopagate.app.data.local.PendingSyncEventEntity
import com.dopagate.app.data.local.RuleEntity
import com.dopagate.app.data.local.TierEntity
import com.dopagate.app.data.local.WalletStateEntity
import com.dopagate.app.data.remote.ApiFactory
import com.dopagate.app.data.remote.DopaGateApi
import com.dopagate.app.data.remote.LeaseRequestDto
import com.dopagate.app.data.remote.LoginDto
import com.dopagate.app.data.remote.SyncBatchDto
import com.dopagate.app.data.remote.SyncEventDto
import com.dopagate.app.domain.model.ActiveLease
import com.dopagate.app.domain.model.ActivityTier
import com.dopagate.app.domain.model.LearningCard
import com.dopagate.app.domain.model.TargetRule
import com.dopagate.app.domain.model.WalletSummary
import com.dopagate.app.domain.repository.DopaGateRepository
import com.google.gson.Gson
import com.google.gson.reflect.TypeToken
import java.time.Instant
import java.util.UUID

class DopaGateRepositoryImpl(context: Context) : DopaGateRepository {
    private val prefs = context.getSharedPreferences("dopagate_prefs", Context.MODE_PRIVATE)
    private val dao = DopaGateDatabase.get(context).dao()
    private val gson = Gson()

    private fun api(): DopaGateApi {
        val url = prefs.getString("server_url", "http://100.64.0.1:8420") ?: "http://100.64.0.1:8420"
        return ApiFactory.create(url) { prefs.getString("jwt_token", null) }
    }

    override suspend fun loginAndSync(serverUrl: String, username: String, password: String): Result<WalletSummary> =
        runCatching {
            prefs.edit().putString("server_url", serverUrl.trim()).apply()
            val token = api().login(LoginDto(username, password))
            prefs.edit().putString("jwt_token", token.access_token).apply()
            syncWithServer().getOrThrow()
        }

    override suspend fun syncWithServer(): Result<WalletSummary> = runCatching {
        val pending = dao.getPendingEvents()
        if (pending.isNotEmpty()) {
            val mapType = object : TypeToken<Map<String, Any>>() {}.type
            val dtoList = pending.map { ev ->
                SyncEventDto(
                    event_id = ev.eventId,
                    event_type = ev.eventType,
                    device_id = "pixel8pro",
                    occurred_at = ev.occurredAt,
                    payload = gson.fromJson(ev.payloadJson, mapType)
                )
            }
            api().pushSyncEvents(SyncBatchDto(dtoList))
            dao.deleteEvents(pending.map { it.eventId })
        }

        val bundle = api().syncBundle(50)
        dao.upsertCards(bundle.cards.map { c ->
            CardEntity(
                id = c.id,
                deckId = c.deck_id,
                cardType = c.card_type,
                question = c.question,
                answer = c.answer,
                optionsJson = gson.toJson(c.options),
                explanation = c.explanation,
                dueAt = c.due_at
            )
        })
        dao.upsertTiers(bundle.tiers.map { t ->
            TierEntity(
                id = t.id,
                name = t.name,
                creditsPerMinute = t.credits_per_minute,
                maxUnlockMinutes = t.max_unlock_minutes,
                passCost = t.pass_cost,
                passMinutes = t.pass_minutes,
                interruptFree = t.interrupt_free == 1
            )
        })
        dao.upsertRules(bundle.rules.map { r ->
            RuleEntity(r.pattern, r.platform, r.tier_id, r.label)
        })
        dao.saveWallet(WalletStateEntity(1, bundle.credits, bundle.streak_count))
        getWalletSummary()
    }

    override suspend fun getWalletSummary(): WalletSummary {
        val wallet = dao.getWallet() ?: WalletStateEntity(1, 0.0, 0)
        return WalletSummary(wallet.credits, wallet.streakCount, dao.pendingCount())
    }

    override suspend fun getNextSprintCards(limit: Int): List<LearningCard> {
        val listType = object : TypeToken<List<String>>() {}.type
        return dao.getDueCards(limit).map {
            LearningCard(
                id = it.id,
                deckId = it.deckId,
                cardType = it.cardType,
                question = it.question,
                answer = it.answer,
                options = gson.fromJson(it.optionsJson, listType) ?: emptyList(),
                explanation = it.explanation,
                dueAt = it.dueAt
            )
        }
    }

    override suspend fun getTiers(): List<ActivityTier> =
        dao.getTiers().map {
            ActivityTier(it.id, it.name, it.creditsPerMinute, it.maxUnlockMinutes, it.passCost, it.passMinutes, it.interruptFree)
        }

    override suspend fun getAndroidRules(): List<TargetRule> =
        dao.getAndroidRules().map { TargetRule(it.pattern, it.platform, it.tierId, it.label) }

    override suspend fun getActiveLeaseForPackage(packageName: String): ActiveLease? {
        val lease = dao.getValidLease(packageName, System.currentTimeMillis()) ?: return null
        return ActiveLease(lease.targetPattern, lease.tierId, lease.expiresAtEpochMs, lease.interruptFree)
    }

    override suspend fun recordCardAnswer(
        card: LearningCard,
        rating: Int,
        isCorrect: Boolean,
        responseMs: Long
    ): WalletSummary {
        val nowIso = Instant.now().toString()
        val payload = mapOf(
            "card_id" to card.id,
            "rating" to rating,
            "is_correct" to isCorrect,
            "response_ms" to responseMs
        )
        dao.enqueueEvent(
            PendingSyncEventEntity(
                eventId = "pixel8-${UUID.randomUUID()}",
                eventType = "sprint_answer",
                occurredAt = nowIso,
                payloadJson = gson.toJson(payload)
            )
        )
        dao.hideUntilSync(card.id)
        val current = dao.getWallet() ?: WalletStateEntity(1, 0.0, 0)
        // Mirrors backend RATING_CREDITS; the server's figure (with speed/streak bonus) replaces it on sync.
        val delta = if (!isCorrect) 0.0 else when (rating) { 2 -> 2.0; 3 -> 5.0; 4 -> 6.0; else -> 0.0 }
        dao.saveWallet(current.copy(credits = current.credits + delta))
        runCatching { syncWithServer() }
        return getWalletSummary()
    }

    override suspend fun flagCardAsSlop(cardId: Long) {
        dao.markSlop(cardId)
        dao.enqueueEvent(
            PendingSyncEventEntity(
                eventId = "pixel8-${UUID.randomUUID()}",
                eventType = "flag_slop",
                occurredAt = Instant.now().toString(),
                payloadJson = gson.toJson(mapOf("card_id" to cardId))
            )
        )
        runCatching { syncWithServer() }
    }

    override suspend fun unlockPackage(packageName: String, passType: String): Result<ActiveLease> = runCatching {
        // Try online lease first; fall back to offline Room wallet if away from network/ADB
        try {
            val dto = api().requestLease(LeaseRequestDto(target = packageName, pass_type = passType))
            val expMs = Instant.parse(dto.expires_at).toEpochMilli()
            val entity = LeaseEntity(dto.target_pattern, dto.tier_id, expMs, dto.interrupt_free)
            dao.upsertLease(entity)
            ActiveLease(entity.targetPattern, entity.tierId, entity.expiresAtEpochMs, entity.interruptFree)
        } catch (_: Exception) {
            val rule = dao.findRule(packageName) ?: RuleEntity(packageName, "android_pkg", "tier1_toxic", packageName)
            val tier = dao.getTiers().firstOrNull { it.id == rule.tierId }
            val minutes = if (passType == "deep_pass" && tier?.passMinutes != null) tier.passMinutes else (tier?.maxUnlockMinutes ?: 8)
            val cost = if (passType == "deep_pass" && tier?.passCost != null) tier.passCost.toDouble() else minutes * (tier?.creditsPerMinute ?: 8.0)
            val wallet = dao.getWallet() ?: WalletStateEntity(1, 0.0, 0)
            require(wallet.credits >= cost) { "Need $cost credits (offline balance: ${wallet.credits})" }
            dao.saveWallet(wallet.copy(credits = wallet.credits - cost))
            val expMs = System.currentTimeMillis() + minutes * 60_000L
            val entity = LeaseEntity(packageName, rule.tierId, expMs, tier?.interruptFree ?: false)
            dao.upsertLease(entity)
            dao.enqueueEvent(
                PendingSyncEventEntity(
                    eventId = "pixel8-${UUID.randomUUID()}",
                    eventType = "local_lease_spend",
                    occurredAt = Instant.now().toString(),
                    payloadJson = gson.toJson(mapOf("target_pattern" to packageName, "credits_spent" to cost))
                )
            )
            ActiveLease(entity.targetPattern, entity.tierId, entity.expiresAtEpochMs, entity.interruptFree)
        }
    }
}
