package com.dopagate.app.ui.mvi

import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import com.dopagate.app.domain.repository.DopaGateRepository
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

class DopaGateViewModel(private val repo: DopaGateRepository) : ViewModel() {
    private val _uiState = MutableStateFlow(DopaGateUiState())
    val uiState: StateFlow<DopaGateUiState> = _uiState.asStateFlow()

    private var cardShownMs: Long = System.currentTimeMillis()

    init {
        onIntent(DopaGateIntent.LoadDashboard)
    }

    fun onIntent(intent: DopaGateIntent) {
        when (intent) {
            is DopaGateIntent.LoadDashboard -> loadDashboard()
            is DopaGateIntent.LoginAndSync -> loginAndSync(intent.serverUrl, intent.username, intent.password)
            is DopaGateIntent.SyncNow -> syncNow()
            is DopaGateIntent.StartSprint -> startSprint()
            is DopaGateIntent.RevealAnswer -> _uiState.update { it.copy(answerRevealed = true) }
            is DopaGateIntent.ToggleWhy -> _uiState.update { it.copy(whyExpanded = !it.whyExpanded) }
            is DopaGateIntent.AnswerCard -> answerCard(intent.rating, intent.isCorrect)
            is DopaGateIntent.FlagSlop -> flagSlop()
            is DopaGateIntent.SetBlockedTarget -> _uiState.update {
                it.copy(blockedPackage = intent.packageName, blockedLabel = intent.label)
            }
            is DopaGateIntent.UnlockTarget -> unlockTarget(intent.packageName, intent.passType)
        }
    }

    private fun loadDashboard() = viewModelScope.launch {
        val wallet = repo.getWalletSummary()
        val tiers = repo.getTiers()
        _uiState.update {
            it.copy(
                credits = wallet.credits,
                streakCount = wallet.streakCount,
                pendingSyncCount = wallet.pendingSyncCount,
                tiers = tiers
            )
        }
    }

    private fun loginAndSync(url: String, user: String, pass: String) = viewModelScope.launch {
        _uiState.update { it.copy(isSyncing = true, statusMessage = null) }
        val result = repo.loginAndSync(url, user, pass)
        result.fold(
            onSuccess = { w ->
                val tiers = repo.getTiers()
                _uiState.update {
                    it.copy(
                        isSyncing = false,
                        credits = w.credits,
                        streakCount = w.streakCount,
                        pendingSyncCount = w.pendingSyncCount,
                        tiers = tiers,
                        statusMessage = "Synced offline card cache!"
                    )
                }
            },
            onFailure = { e ->
                _uiState.update { it.copy(isSyncing = false, statusMessage = e.message ?: "Sync failed") }
            }
        )
    }

    private fun syncNow() = viewModelScope.launch {
        _uiState.update { it.copy(isSyncing = true) }
        repo.syncWithServer().fold(
            onSuccess = { w ->
                _uiState.update {
                    it.copy(
                        isSyncing = false,
                        credits = w.credits,
                        streakCount = w.streakCount,
                        pendingSyncCount = w.pendingSyncCount,
                        statusMessage = "Synced!"
                    )
                }
            },
            onFailure = { e ->
                _uiState.update { it.copy(isSyncing = false, statusMessage = "Offline mode: ${e.message}") }
            }
        )
    }

    private fun startSprint() = viewModelScope.launch {
        val cards = repo.getNextSprintCards(5)
        cardShownMs = System.currentTimeMillis()
        _uiState.update {
            it.copy(
                sprintCards = cards,
                currentCardIndex = 0,
                answerRevealed = false,
                whyExpanded = false,
                statusMessage = if (cards.isEmpty()) "No cached cards — sync first!" else null
            )
        }
    }

    private fun answerCard(rating: Int, isCorrect: Boolean) = viewModelScope.launch {
        val state = _uiState.value
        val card = state.sprintCards.getOrNull(state.currentCardIndex) ?: return@launch
        val elapsed = System.currentTimeMillis() - cardShownMs
        val wallet = repo.recordCardAnswer(card, rating, isCorrect, elapsed)
        val nextIdx = state.currentCardIndex + 1
        cardShownMs = System.currentTimeMillis()
        _uiState.update {
            it.copy(
                credits = wallet.credits,
                pendingSyncCount = wallet.pendingSyncCount,
                currentCardIndex = nextIdx,
                answerRevealed = false,
                whyExpanded = false,
                sprintCards = if (nextIdx >= state.sprintCards.size) emptyList() else state.sprintCards
            )
        }
    }

    private fun flagSlop() = viewModelScope.launch {
        val state = _uiState.value
        val card = state.sprintCards.getOrNull(state.currentCardIndex) ?: return@launch
        repo.flagCardAsSlop(card.id)
        val remaining = state.sprintCards.toMutableList().apply { removeAt(state.currentCardIndex) }
        _uiState.update {
            it.copy(
                sprintCards = remaining,
                answerRevealed = false,
                whyExpanded = false,
                statusMessage = "Card nuked as slop."
            )
        }
    }

    private fun unlockTarget(pkg: String, passType: String) = viewModelScope.launch {
        repo.unlockPackage(pkg, passType).fold(
            onSuccess = {
                loadDashboard()
                _uiState.update {
                    it.copy(
                        blockedPackage = null,
                        blockedLabel = null,
                        statusMessage = "Unlocked $pkg!"
                    )
                }
            },
            onFailure = { e ->
                _uiState.update { it.copy(statusMessage = e.message ?: "Not enough credits") }
            }
        )
    }

    class Factory(private val repo: DopaGateRepository) : ViewModelProvider.Factory {
        @Suppress("UNCHECKED_CAST")
        override fun <T : ViewModel> create(modelClass: Class<T>): T = DopaGateViewModel(repo) as T
    }
}
