package com.dopagate.app

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.viewModels
import androidx.compose.runtime.getValue
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.dopagate.app.data.repository.DopaGateRepositoryImpl
import com.dopagate.app.ui.components.DopaGateScreen
import com.dopagate.app.ui.mvi.DopaGateIntent
import com.dopagate.app.ui.mvi.DopaGateViewModel

class MainActivity : ComponentActivity() {
    private val viewModel: DopaGateViewModel by viewModels {
        DopaGateViewModel.Factory(DopaGateRepositoryImpl(applicationContext))
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        handleGateIntent(intent)
        setContent {
            val state by viewModel.uiState.collectAsStateWithLifecycle()
            DopaGateScreen(state = state, onIntent = viewModel::onIntent)
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleGateIntent(intent)
    }

    private fun handleGateIntent(intent: Intent?) {
        val pkg = intent?.getStringExtra("blocked_package") ?: return
        val label = intent.getStringExtra("blocked_label")
        viewModel.onIntent(DopaGateIntent.SetBlockedTarget(pkg, label))
    }
}
