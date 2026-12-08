package com.dopagate.app.ui.components

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.dopagate.app.ui.mvi.DopaGateIntent
import com.dopagate.app.ui.mvi.DopaGateUiState

@Composable
fun DopaGateScreen(
    state: DopaGateUiState,
    onIntent: (DopaGateIntent) -> Unit
) {
    var serverUrl by remember { mutableStateOf("http://100.64.0.1:8420") }
    var username by remember { mutableStateOf("hsf003") }
    var password by remember { mutableStateOf("dopagate-local") }

    Surface(
        modifier = Modifier.fillMaxSize(),
        color = Color(0xFF0D1117),
        contentColor = Color(0xFFE6EDF3)
    ) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            Text(
                text = "DopaGate · Pixel 8 Pro",
                style = MaterialTheme.typography.headlineSmall,
                fontWeight = FontWeight.Bold
            )

            Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF161B22))) {
                Column(Modifier.padding(14.dp)) {
                    Text(
                        text = "${"%.1f".format(state.credits)} credits  ·  ${state.streakCount}d streak",
                        style = MaterialTheme.typography.titleMedium,
                        color = Color(0xFF3FB950),
                        fontWeight = FontWeight.Bold
                    )
                    Text(
                        text = "Offline queue: ${state.pendingSyncCount} events",
                        style = MaterialTheme.typography.bodySmall,
                        color = Color(0xFF8B949E)
                    )
                }
            }

            state.blockedPackage?.let { pkg ->
                Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF3D181A))) {
                    Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text(
                            text = "${state.blockedLabel ?: pkg} is gated",
                            fontWeight = FontWeight.Bold,
                            color = Color(0xFFFFA198)
                        )
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Button(onClick = { onIntent(DopaGateIntent.UnlockTarget(pkg, "burst")) }) {
                                Text("Unlock Burst")
                            }
                            OutlinedButton(onClick = { onIntent(DopaGateIntent.StartSprint) }) {
                                Text("Earn Credits")
                            }
                        }
                    }
                }
            }

            val activeCard = state.sprintCards.getOrNull(state.currentCardIndex)
            if (activeCard == null) {
                Button(
                    modifier = Modifier.fillMaxWidth(),
                    onClick = { onIntent(DopaGateIntent.StartSprint) }
                ) {
                    Text("Start 2-Min Offline Sprint")
                }
            } else {
                Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF161B22))) {
                    Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween
                        ) {
                            Text("Card ${state.currentCardIndex + 1} / ${state.sprintCards.size}", color = Color(0xFF8B949E))
                            TextButton(onClick = { onIntent(DopaGateIntent.FlagSlop) }) {
                                Text("Slop / Too Long", color = Color(0xFFF85149))
                            }
                        }

                        Text(activeCard.question, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)

                        if (activeCard.cardType == "mcq" && activeCard.options.isNotEmpty()) {
                            activeCard.options.forEach { opt ->
                                OutlinedButton(
                                    modifier = Modifier.fillMaxWidth(),
                                    onClick = {
                                        val ok = opt == activeCard.answer
                                        onIntent(DopaGateIntent.AnswerCard(if (ok) 3 else 1, ok))
                                    }
                                ) {
                                    Text(opt, color = Color(0xFFE6EDF3))
                                }
                            }
                        } else if (!state.answerRevealed) {
                            Button(onClick = { onIntent(DopaGateIntent.RevealAnswer) }) {
                                Text("Reveal Answer")
                            }
                        } else {
                            Text(activeCard.answer, color = Color(0xFF3FB950), fontWeight = FontWeight.Bold)
                            if (activeCard.explanation.isNotBlank()) {
                                TextButton(onClick = { onIntent(DopaGateIntent.ToggleWhy) }) {
                                    Text(if (state.whyExpanded) "Hide Why" else "Why?")
                                }
                                if (state.whyExpanded) {
                                    Text(activeCard.explanation, color = Color(0xFF8B949E))
                                }
                            }
                            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                Button(
                                    colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF6E2426)),
                                    onClick = { onIntent(DopaGateIntent.AnswerCard(1, false)) }
                                ) { Text("Again") }
                                Button(onClick = { onIntent(DopaGateIntent.AnswerCard(3, true)) }) { Text("Good") }
                                Button(onClick = { onIntent(DopaGateIntent.AnswerCard(4, true)) }) { Text("Easy") }
                            }
                        }
                    }
                }
            }

            state.statusMessage?.let {
                Text(it, color = Color(0xFF58A6FF), style = MaterialTheme.typography.bodySmall)
            }

            Spacer(Modifier.height(6.dp))
            Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF161B22))) {
                Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("Server Sync (Tailscale / LAN)", fontWeight = FontWeight.Bold)
                    OutlinedTextField(value = serverUrl, onValueChange = { serverUrl = it }, label = { Text("Server URL") })
                    OutlinedTextField(value = username, onValueChange = { username = it }, label = { Text("Username") })
                    OutlinedTextField(value = password, onValueChange = { password = it }, label = { Text("Password") })
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button(
                            enabled = !state.isSyncing,
                            onClick = { onIntent(DopaGateIntent.LoginAndSync(serverUrl, username, password)) }
                        ) { Text("Connect & Cache 50 Cards") }
                        OutlinedButton(
                            enabled = !state.isSyncing,
                            onClick = { onIntent(DopaGateIntent.SyncNow) }
                        ) { Text("Sync") }
                    }
                }
            }
        }
    }
}
