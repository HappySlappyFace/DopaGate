package com.dopagate.app.data.local

import android.content.Context
import androidx.room.Dao
import androidx.room.Database
import androidx.room.Entity
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.PrimaryKey
import androidx.room.Query
import androidx.room.Room
import androidx.room.RoomDatabase

@Entity(tableName = "cards")
data class CardEntity(
    @PrimaryKey val id: Long,
    val deckId: Long,
    val cardType: String,
    val question: String,
    val answer: String,
    val optionsJson: String,
    val explanation: String,
    val dueAt: String,
    val status: String = "active"
)

@Entity(tableName = "tiers")
data class TierEntity(
    @PrimaryKey val id: String,
    val name: String,
    val creditsPerMinute: Double,
    val maxUnlockMinutes: Int,
    val passCost: Int?,
    val passMinutes: Int?,
    val interruptFree: Boolean
)

@Entity(tableName = "rules")
data class RuleEntity(
    @PrimaryKey val pattern: String,
    val platform: String,
    val tierId: String,
    val label: String
)

@Entity(tableName = "leases")
data class LeaseEntity(
    @PrimaryKey val targetPattern: String,
    val tierId: String,
    val expiresAtEpochMs: Long,
    val interruptFree: Boolean
)

@Entity(tableName = "pending_sync_events")
data class PendingSyncEventEntity(
    @PrimaryKey val eventId: String,
    val eventType: String,
    val occurredAt: String,
    val payloadJson: String
)

@Entity(tableName = "wallet_state")
data class WalletStateEntity(
    @PrimaryKey val id: Int = 1,
    val credits: Double,
    val streakCount: Int
)

@Dao
interface DopaGateDao {
    @Query("SELECT * FROM cards WHERE status = 'active' AND julianday(dueAt) <= julianday('now') ORDER BY dueAt ASC LIMIT :limit")
    suspend fun getDueCards(limit: Int): List<CardEntity>

    // The server owns FSRS scheduling; hide an answered card until the next sync brings its real due date.
    @Query("UPDATE cards SET dueAt = '9999-12-31T00:00:00Z' WHERE id = :cardId")
    suspend fun hideUntilSync(cardId: Long)

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertCards(cards: List<CardEntity>)

    @Query("UPDATE cards SET status = 'flagged_slop' WHERE id = :cardId")
    suspend fun markSlop(cardId: Long)

    @Query("SELECT * FROM tiers")
    suspend fun getTiers(): List<TierEntity>

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertTiers(tiers: List<TierEntity>)

    @Query("SELECT * FROM rules WHERE platform = 'android_pkg'")
    suspend fun getAndroidRules(): List<RuleEntity>

    @Query("SELECT * FROM rules WHERE pattern = :pkg LIMIT 1")
    suspend fun findRule(pkg: String): RuleEntity?

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertRules(rules: List<RuleEntity>)

    @Query("SELECT * FROM leases WHERE targetPattern = :pkg AND expiresAtEpochMs > :nowMs LIMIT 1")
    suspend fun getValidLease(pkg: String, nowMs: Long): LeaseEntity?

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertLease(lease: LeaseEntity)

    @Insert(onConflict = OnConflictStrategy.IGNORE)
    suspend fun enqueueEvent(event: PendingSyncEventEntity)

    @Query("SELECT * FROM pending_sync_events ORDER BY occurredAt ASC")
    suspend fun getPendingEvents(): List<PendingSyncEventEntity>

    @Query("DELETE FROM pending_sync_events WHERE eventId IN (:ids)")
    suspend fun deleteEvents(ids: List<String>)

    @Query("SELECT COUNT(*) FROM pending_sync_events")
    suspend fun pendingCount(): Int

    @Query("SELECT * FROM wallet_state WHERE id = 1")
    suspend fun getWallet(): WalletStateEntity?

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun saveWallet(wallet: WalletStateEntity)
}

@Database(
    entities = [
        CardEntity::class,
        TierEntity::class,
        RuleEntity::class,
        LeaseEntity::class,
        PendingSyncEventEntity::class,
        WalletStateEntity::class
    ],
    version = 1,
    exportSchema = false
)
abstract class DopaGateDatabase : RoomDatabase() {
    abstract fun dao(): DopaGateDao

    companion object {
        @Volatile
        private var instance: DopaGateDatabase? = null

        fun get(context: Context): DopaGateDatabase =
            instance ?: synchronized(this) {
                instance ?: Room.databaseBuilder(
                    context.applicationContext,
                    DopaGateDatabase::class.java,
                    "dopagate.db"
                ).build().also { instance = it }
            }
    }
}
