package com.dopagate.app.data.remote

import okhttp3.Interceptor
import okhttp3.OkHttpClient
import okhttp3.Response
import retrofit2.Retrofit
import retrofit2.converter.gson.GsonConverterFactory
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Query

data class LoginDto(val username: String, val password: String)
data class TokenDto(val access_token: String, val username: String)

data class CardDto(
    val id: Long,
    val deck_id: Long,
    val card_type: String,
    val question: String,
    val answer: String,
    val options: List<String>,
    val explanation: String,
    val due_at: String
)

data class TierDto(
    val id: String,
    val name: String,
    val credits_per_minute: Double,
    val max_unlock_minutes: Int,
    val pass_cost: Int?,
    val pass_minutes: Int?,
    val interrupt_free: Int
)

data class RuleDto(
    val pattern: String,
    val platform: String,
    val tier_id: String,
    val label: String
)

data class LeaseDto(
    val target_pattern: String,
    val tier_id: String,
    val expires_at: String,
    val interrupt_free: Boolean
)

data class SyncBundleDto(
    val credits: Double,
    val streak_count: Int,
    val cards: List<CardDto>,
    val tiers: List<TierDto>,
    val rules: List<RuleDto>
)

data class SyncEventDto(
    val event_id: String,
    val event_type: String,
    val device_id: String,
    val occurred_at: String,
    val payload: Map<String, Any>
)

data class SyncBatchDto(val events: List<SyncEventDto>)
data class SyncResultDto(val processed: Int, val skipped_duplicates: Int, val credits: Double)

data class LeaseRequestDto(
    val target: String,
    val platform: String = "android_pkg",
    val device_id: String = "pixel8pro",
    val pass_type: String = "burst"
)

interface DopaGateApi {
    @POST("/api/v1/auth/login")
    suspend fun login(@Body body: LoginDto): TokenDto

    @GET("/api/v1/sync/bundle")
    suspend fun syncBundle(@Query("card_limit") cardLimit: Int = 50): SyncBundleDto

    @POST("/api/v1/sync/events")
    suspend fun pushSyncEvents(@Body body: SyncBatchDto): SyncResultDto

    @POST("/api/v1/leases/request")
    suspend fun requestLease(@Body body: LeaseRequestDto): LeaseDto
}

class AuthInterceptor(private val tokenProvider: () -> String?) : Interceptor {
    override fun intercept(chain: Interceptor.Chain): Response {
        val token = tokenProvider()
        val req = if (!token.isNullOrBlank()) {
            chain.request().newBuilder()
                .addHeader("Authorization", "Bearer $token")
                .build()
        } else {
            chain.request()
        }
        return chain.proceed(req)
    }
}

object ApiFactory {
    fun create(baseUrl: String, tokenProvider: () -> String?): DopaGateApi {
        val client = OkHttpClient.Builder()
            .addInterceptor(AuthInterceptor(tokenProvider))
            .build()
        return Retrofit.Builder()
            .baseUrl(if (baseUrl.endsWith("/")) baseUrl else "$baseUrl/")
            .client(client)
            .addConverterFactory(GsonConverterFactory.create())
            .build()
            .create(DopaGateApi::class.java)
    }
}
